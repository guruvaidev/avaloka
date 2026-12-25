import logging
import json
import os
import time
from datetime import date, datetime, timezone
from typing import Optional

from langchain_core.messages import AIMessage
from celery import Celery, Task
from celery.schedules import crontab
from celery.exceptions import SoftTimeLimitExceeded, WorkerLostError
from celery.signals import worker_init
from celery.worker.request import Request
from celery.utils.log import get_logger
from redbeat.schedulers import RedBeatScheduler, RedBeatSchedulerEntry, RedBeatJSONEncoder, RedBeatJSONDecoder, get_redis, ensure_conf
from dotenv import load_dotenv

from app.agents import execution_agent
from app.agents.mta_v2.failure_diagnostics import (
    TRAINING_FAILURE_MESSAGE,
    build_training_failure,
    format_training_failure,
)
from app.graph.etl_state import ETLState
from app.core.scheduled_run_context import scheduled_run_context
from app.core import run_truth
from app.core import celery_results
from app.utils import convert_message_objects_to_dicts, convert_message_dicts_to_objects

logger = logging.getLogger(__name__)

load_dotenv()
REDIS_URL = os.getenv("CELERY_REDIS_URL", "redis://avaloka-redis:6379/0")
# Results: Redis is the cache, Postgres the record (app/core/celery_results.py).
# A finished result is kept in Redis for CELERY_RESULT_EXPIRES seconds (7 days
# by default) and in public.celery_task_results for CELERY_RESULT_RETENTION_DAYS.
celery_app = Celery('celery_app', broker=REDIS_URL, backend=celery_results.backend_url(REDIS_URL))
celery_app.conf.update(
    # For the task name and date_done; the backend drops args and kwargs.
    result_extended=True,
    result_expires=celery_results.result_expires_from_env(),
    # The soft limit must fire first: it raises SoftTimeLimitExceeded inside
    # the task, which agent_task records as a failed run. The hard limit only
    # kills the process; _ScheduledRunRequest.on_timeout records that one.
    task_soft_time_limit=1800,   # Ray jobs can take long, so 30 minutes of work
    task_time_limit=1860,        # then 60 s to write the failure before the kill
    worker_prefetch_multiplier=1,
    task_track_started=True,
    beat_scheduler="app.core.celery_app:AvalokaScheduler",
    redbeat_redis_url=REDIS_URL,
)
ensure_conf(celery_app)

class AvalokaJSONEncoder(RedBeatJSONEncoder):
    def default(self, obj):
        if isinstance(obj, date) and not isinstance(obj, datetime):
            return {
                '__type__': 'date',
                'year': obj.year,
                'month': obj.month,
                'day': obj.day,
            }

        return super().default(obj)


class AvalokaJSONDecoder(RedBeatJSONDecoder):
    def dict_to_object(self, d):
        if d.get('__type__') == 'date':
            return date(d['year'], d['month'], d['day'])
        return super().dict_to_object(d)


class AvalokaEntry(RedBeatSchedulerEntry):
    def __init__(self, name=None, task=None, schedule=None, args=None, kwargs=None, enabled=True, options=None, max_runs: int = -1, **clsargs):
        super().__init__(name, task, schedule, args, kwargs, enabled, options, **clsargs)
        self.max_runs = max_runs

    def save(self):
        definition = {
            'name': self.name,
            'task': self.task,
            'args': self.args,
            'kwargs': self.kwargs,
            'options': self.options,
            'schedule': self.schedule,
            'enabled': self.enabled,
            'max_runs': self.max_runs
        }
        meta = {
            'last_run_at': self.last_run_at,
        }
        with get_redis(self.app).pipeline() as pipe:
            pipe.hset(self.key, 'definition', json.dumps(definition, cls=AvalokaJSONEncoder))
            pipe.hsetnx(self.key, 'meta', json.dumps(meta, cls=AvalokaJSONEncoder))
            pipe.zadd(self.app.redbeat_conf.schedule_key, {self.key: self.score})
            pipe.execute()

        return self

# Housekeeping entries that run every few minutes for ever: the scheduler does
# not append their run ids to task_data (which exists for user schedules' run
# history and would otherwise grow without end).
_UNTRACKED_BEAT_ENTRIES = {"reap-idle-user-ray-clusters", "purge-celery-task-results",
                           "reap-legacy-trainer-clusters"}


class AvalokaScheduler(RedBeatScheduler):
    Entry = AvalokaEntry

    def __init__(self, *args, **kwargs):
        del kwargs["max_interval"]
        super().__init__(max_interval=60, *args, **kwargs)

    def maybe_due(self, entry: AvalokaEntry, **kwargs):
        logger = get_logger('celery.beat')

        is_due, next_time_to_run = entry.is_due()

        if is_due:
            logger.info('Scheduler: Sending due task %s (%s)', entry.name, entry.task)
            # entry.name == the task_id the API queries runs by. Hand it to the
            # worker (transient, per-dispatch) so it can key scheduled_runs rows.
            try:
                if entry.args and isinstance(entry.args[0], dict):
                    entry.args[0]["schedule_id"] = entry.name
            except Exception:
                logger.debug('Scheduler: could not tag schedule_id on %s', entry.name)
            try:
                result = self.apply_async(entry, **kwargs)
            except Exception as exc:
                logger.exception('Scheduler: Message Error: %s', exc)
            else:
                if result and hasattr(result, 'id') and entry.name not in _UNTRACKED_BEAT_ENTRIES:
                    with get_redis(self.app).pipeline() as pipe:
                        if entry.max_runs > -1 and entry.total_run_count + 1 >= entry.max_runs:
                            entry.enabled = False
                            definition = {
                                'name': entry.name,
                                'task': entry.task,
                                'args': entry.args,
                                'kwargs': entry.kwargs,
                                'options': entry.options,
                                'schedule': entry.schedule,
                                'enabled': entry.enabled,
                                'max_runs': entry.max_runs
                            }
                            pipe.hset(entry.key, 'definition', json.dumps(definition, cls=AvalokaJSONEncoder))

                        pipe.hget(entry.key, 'task_data')

                        task_data = json.loads(pipe.execute()[-1] or '{}', cls=AvalokaJSONDecoder)
                        task_ids = task_data.get("task_ids", [])
                        task_run_at = task_data.get("task_run_at", [])

                        task_data["task_ids"] = [*task_ids, result.id]
                        task_data["task_run_at"] = [*task_run_at, datetime.now(timezone.utc)]

                        pipe.hset(
                            entry.key, 'task_data', json.dumps(task_data, cls=AvalokaJSONEncoder)
                        )
                        pipe.execute()
                    logger.debug('Scheduler: %s sent. id->%s', entry.task, result.id)
                else:
                    logger.debug('Scheduler: %s sent.', entry.task)
        return next_time_to_run
    
    @staticmethod
    def get_last_run_task_id(task_id: str, generate_key: bool = True) -> Optional[str]:
        key = (
            RedBeatSchedulerEntry.generate_key(celery_app, task_id)
            if generate_key
            else task_id
        )
        with get_redis(celery_app).pipeline() as pipe:
            pipe.hget(key, 'task_data')
            task_ids = json.loads(pipe.execute()[0] or '{}', cls=AvalokaJSONDecoder).get("task_ids", [])
            return (task_ids[-1] if task_ids else None)
        
    @staticmethod
    def get_last_run_at(task_id: str, generate_key: bool = True) -> Optional[str]:
        key = (
            RedBeatSchedulerEntry.generate_key(celery_app, task_id)
            if generate_key
            else task_id
        )
        with get_redis(celery_app).pipeline() as pipe:
            pipe.hget(key, 'task_data')
            task_run_at = json.loads(pipe.execute()[0] or '{}', cls=AvalokaJSONDecoder).get("task_run_at", [])
            return (task_run_at[-1] if task_run_at else None)
        
    @staticmethod
    def get_task_ids(task_id: str, generate_key: bool = True) -> list[str]:
        key = (
            RedBeatSchedulerEntry.generate_key(celery_app, task_id)
            if generate_key
            else task_id
        )
        with get_redis(celery_app).pipeline() as pipe:
            pipe.hget(key, 'task_data')
            task_ids = json.loads(pipe.execute()[0] or '{}', cls=AvalokaJSONDecoder).get("task_ids", [])
            return task_ids or []
    
    @staticmethod
    def get_all_timestamps(task_id: str, generate_key: bool = True) -> list[str]:
        key = (
            RedBeatSchedulerEntry.generate_key(celery_app, task_id)
            if generate_key
            else task_id
        )
        with get_redis(celery_app).pipeline() as pipe:
            pipe.hget(key, 'task_data')
            task_run_at = json.loads(pipe.execute()[0] or '{}', cls=AvalokaJSONDecoder).get("task_run_at", [])
            return task_run_at or []
    
    @staticmethod
    def get_task_ids_with_timestamp(task_id: str, generate_key: bool = True) -> list[tuple[str, datetime]]:
        key = (
            RedBeatSchedulerEntry.generate_key(celery_app, task_id)
            if generate_key
            else task_id
        )
        with get_redis(celery_app).pipeline() as pipe:
            pipe.hget(key, 'task_data')
            task_data = json.loads(pipe.execute()[0] or '{}', cls=AvalokaJSONDecoder)
            return list(zip(task_data.get("task_ids", []), task_data.get("task_run_at", []))) or []


from celery import current_task
_SCHEDULED_RUNS_TABLE = os.getenv("SUPABASE_SCHEDULED_RUNS_TABLE", "scheduled_runs")
_SCHEDULED_RUN_ROW_CAP = int(os.getenv("SCHEDULED_RUN_OUTPUT_ROW_CAP", "5000"))


@worker_init.connect
def _register_side_tasks(**_kwargs):
    """Register tasks the API dispatches with ``.delay()`` from other modules.

    Seen on the kind deploy: every scheduled run ended with
    ``KeyError: 'app.services.episodic_recorder.record_execution_episode'`` in
    the worker, because nothing on the worker side imported that module, so
    the execution insight was never recorded. A failing import only logs: the
    recorder is a side channel, not the run.
    """
    try:
        import app.services.episodic_recorder  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        logger.warning("[worker] episodic recorder task not registered (%s: %s)", type(exc).__name__, exc)
    try:
        from app.infra import training_tasks
        training_tasks.tasks()
        training_tasks.poll_task()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[worker] training tasks not registered (%s: %s)", type(exc).__name__, exc)


@worker_init.connect
def _check_result_store_config(**_kwargs):
    """Say at start-up, not only at 03:17, when the result retention is invalid."""
    try:
        celery_results.retention_days()
    except celery_results.ResultStoreConfigError as exc:
        logger.error("[results] invalid configuration: %s. The daily purge refuses to run until it is fixed.", exc)


def _supabase():
    # Lazy import to avoid an import-time cycle with the persistence layer.
    from app.agents.sampling_persistence import get_supabase_client
    return get_supabase_client()


def _record_run_start(schedule_id: str, execution_id: str, state: dict) -> None:
    def _q():
        client = _supabase()
        existing = (client.table(_SCHEDULED_RUNS_TABLE)
                    .select("run_id", count="exact")
                    .eq("schedule_id", schedule_id).execute())
        run_number = (getattr(existing, "count", None) or 0) + 1
        client.table(_SCHEDULED_RUNS_TABLE).upsert({
            "run_id":      execution_id,
            "schedule_id": schedule_id,
            "session_id":  state.get("session_id"),
            "user_id":     state.get("user_id") or "",
            "run_number":  run_number,
            "status":      "running",
            "started_at":  datetime.now(timezone.utc).isoformat(),
        }).execute()
    try:
        _q()
    except Exception:
        logger.warning("[runs] start-write failed for %s", execution_id, exc_info=True)


def _record_ray_job_submission(
    schedule_id: str,
    execution_id: str,
    metadata: dict,
) -> None:
    """Persist the nested Ray identity while its Celery run is still active."""
    ray_job = {
        key: str(metadata[key])
        for key in ("job_id", "status", "dashboard_url", "namespace")
        if metadata.get(key)
    }
    if not ray_job.get("job_id"):
        return

    try:
        (_supabase().table(_SCHEDULED_RUNS_TABLE)
         .update({"status": "running", "result": {"ray_job": ray_job}})
         .eq("schedule_id", schedule_id)
         .eq("run_id", execution_id)
         .execute())
    except Exception:
        logger.warning(
            "[runs] Ray submission metadata write failed for %s",
            execution_id,
            exc_info=True,
        )


def _output_json_from_state(final: dict):
    """Decode the inlined output CSV to rows; None if too big or absent."""
    ofd = (final or {}).get("output_file_data")
    if not (isinstance(ofd, dict) and str(ofd.get("content", "")).startswith("data:text/csv;base64,")):
        return None
    import base64, csv, io
    try:
        b64 = ofd["content"].split("base64,", 1)[1]
        rows = list(csv.DictReader(io.StringIO(base64.b64decode(b64).decode())))
        return rows if len(rows) <= _SCHEDULED_RUN_ROW_CAP else None
    except Exception:
        return None


def _training_failure_from_final(final: dict) -> dict | None:
    """Return the structured MTA failure carried by a scheduled final state."""
    if not isinstance(final, dict):
        return None
    training_result = final.get("training_result") or {}
    if not isinstance(training_result, dict):
        return None
    failure = training_result.get("failure")
    if isinstance(failure, dict):
        return failure
    error = (
        training_result.get("error")
        or training_result.get("execution_error")
        or final.get("training_error")
    )
    if error or training_result.get("status") == "error":
        return build_training_failure(error or "Model training failed without an error message.")
    return None


def _ray_job_from_final(final: dict) -> dict | None:
    """Return user-visible Ray metadata from a completed MTA state."""
    if not isinstance(final, dict):
        return None
    training_result = final.get("training_result") or {}
    if not isinstance(training_result, dict) or not training_result.get("ray_job_id"):
        return None
    return {
        key: str(value)
        for key, value in {
            "job_id": training_result.get("ray_job_id"),
            "status": training_result.get("ray_job_status") or training_result.get("status"),
            "dashboard_url": training_result.get("dashboard_url"),
            "namespace": training_result.get("ray_namespace"),
        }.items()
        if value
    }


NOTHING_RAN_MESSAGE = "Nothing was executed: the scheduled analysis produced no execution result."


class ScheduledRunFailed(RuntimeError):
    """A scheduled run that finished without doing its work.

    Raised after the run row is written, so Celery records FAILURE rather than
    SUCCESS for it. The message is what the user is told, in plain words; the
    logs stay on the run row.
    """


def _run_status_from_final(final: dict, task_type: str | None = None):
    """(status, error) for scheduled_runs; status is derived from run truth."""
    status, error, _truth = _run_outcome_from_final(final, task_type=task_type)
    return status, error


def _run_outcome_from_final(final: dict, task_type: str | None = None):
    """(status, error, run_truth) for a scheduled run's final state.

    A run that executed nothing is a failure, never a success: a non-dict
    final state, or an execute run with no execution_result status.
    """
    status, error = _legacy_status_from_final(final, task_type=task_type)
    truth = run_truth.classify_scheduled_with_recovery(
        final,
        task_type=task_type or "execute",
        training_failure=error if task_type == "training" and status == "failure" else None,
    )
    if truth["outcome"] == run_truth.FAILED and status != "failure":
        error = NOTHING_RAN_MESSAGE if truth["reason_code"] == "nothing_ran" else truth["reason"]
    elif status == "failure" and truth["outcome"] != run_truth.FAILED:
        # One outcome per run: the stricter reading wins.
        truth = run_truth.failed("exception", kind="scheduled", detail=error, scope=truth["scope"])
    return run_truth.legacy_status(truth["outcome"]), error, truth


def _legacy_status_from_final(final: dict, task_type: str | None = None):
    if not isinstance(final, dict):
        return "failure", NOTHING_RAN_MESSAGE
    if task_type == "training":
        failure = _training_failure_from_final(final)
        if failure:
            return "failure", format_training_failure(failure)
        training_result = final.get("training_result") or {}
        mlflow_run_id = (
            training_result.get("mlflow_run_id")
            if isinstance(training_result, dict)
            else None
        ) or final.get("mlflow_run_id")
        if not final.get("training_completed") or not mlflow_run_id:
            return "failure", TRAINING_FAILURE_MESSAGE
    er = final.get("execution_result") or {}
    st = str(er.get("status", "")).lower()
    if st and st not in ("success", "succeeded", "completed", "done"):
        return "failure", str(er.get("error") or "execution failed")
    for _k in ("configure_inference_error", "stop_inference_error", "inference_error", "training_error"):
        if final.get(_k):
            return "failure", str(final.get(_k))
    if final.get("error"):
        return "failure", str(final.get("error"))
    return "success", None


def scheduled_failure_message(final: dict, task_type: str | None, error: str | None) -> str:
    """What the user is told about a failed scheduled run, in plain words.

    The raw error (a traceback, stderr) stays on the run row's logs; the
    training wording is #522's, the analysis wording is analysis_outcome's.
    """
    if task_type == "training":
        failure = _training_failure_from_final(final)
        return format_training_failure(failure) if failure else (error or TRAINING_FAILURE_MESSAGE)
    if error == NOTHING_RAN_MESSAGE:
        return NOTHING_RAN_MESSAGE
    if task_type == "sample_profile":
        return "The full profile of this dataset could not be built; the quick profile still stands."
    if task_type in {"start_inference", "stop_inference"}:
        return "The scheduled inference service change did not complete."
    er = (final or {}).get("execution_result") if isinstance(final, dict) else None
    if isinstance(er, dict) and str(er.get("status", "")).lower() == "refused":
        # MAJ-030: the code ran but the output contract refused the result. The
        # run truth's reason says what was not answered; that is the message,
        # never a guess about the code having crashed.
        reason = (str(error or "").splitlines() or [""])[0].strip()
        return reason or "The scheduled analysis did not answer the question, so its result was not shown."
    from app.agents.analysis_outcome import failure_detail, plain_failure_reason

    detail = failure_detail(final) if isinstance(final, dict) else ""
    return f"The scheduled analysis failed: {plain_failure_reason(detail or error)}."


def _record_run_finish(
    schedule_id: str,
    execution_id: str,
    final: dict,
    t0: float,
    scheduled_state: dict | None = None,
) -> None:
    schedule_data = (scheduled_state or {}).get("task_schedule") or {}
    task_type = str(schedule_data.get("task_type") or "execute")
    tr = (final or {}).get("training_result") if isinstance(final, dict) else None
    if task_type == "training" and isinstance(tr, dict) and tr.get("status") == "submitted":
        # Submit-only Ray training: this Celery run only submitted the RayJob.
        # The row stays `running`; poll_training_job closes it when the job ends.
        def _q_running():
            _supabase().table(_SCHEDULED_RUNS_TABLE).update({
                "status": "running",
                "result": {"message": f"Training submitted to the shared Ray cluster (job {tr.get('ray_job_name')}).",
                           "ray_job": _ray_job_from_final(final)},
            }).eq("run_id", execution_id).execute()
        try:
            _q_running()
        except Exception:
            logger.warning("[runs] submitted-write failed for %s", execution_id, exc_info=True)
        return
    status, error, truth = _run_outcome_from_final(final, task_type=task_type)
    completion_message = None
    if task_type == "training" and status == "failure":
        completion_message = error or TRAINING_FAILURE_MESSAGE
    def _q():
        client = _supabase()
        client.table(_SCHEDULED_RUNS_TABLE).update({
            "status":      status,
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            #"result":      {"output_json": _output_json_from_state(final)},
            "result": {
                "run_truth": truth,
                # The output contract's reasons (MAJ-030). A refused result is
                # run_truth failed/output_contract and has no output_json.
                "output_contract": ((final or {}).get("execution_result") or {}).get("output_contract"),
                "output_json": _output_json_from_state(final),
                "logs": None if task_type == "training" and status == "failure" else _logs_from_final(final),
                "message": completion_message,
                "ray_job": _ray_job_from_final(final),
                "data_scope": ((final or {}).get("execution_result") or {}).get("data_scope"),
            },
            "error":       error,
        }).eq("run_id", execution_id).execute()
    try:
        _q()
    except Exception:
        logger.warning("[runs] finish-write failed for %s", execution_id, exc_info=True)


import traceback as _tb
def _record_run_failure(
    schedule_id: str,
    execution_id: str,
    exc: Exception,
    t0: float,
    scheduled_state: dict | None = None,
) -> None:
    logs = [f"[error] {exc}", _tb.format_exc()]
    is_training = ((scheduled_state or {}).get("task_schedule") or {}).get("task_type") == "training"
    result = {"logs": logs}
    error = str(exc)
    if is_training:
        failure = build_training_failure(exc, logs="\n".join(logs))
        safe_message = format_training_failure(failure)
        result = {"logs": None, "message": safe_message}
        error = safe_message
    timed_out = isinstance(exc, SoftTimeLimitExceeded)
    result["run_truth"] = run_truth.failed(
        "timeout" if timed_out else "exception",
        kind="scheduled",
        detail="the task's soft time limit was reached" if timed_out else error,
    )
    def _q():
        client = _supabase()
        client.table(_SCHEDULED_RUNS_TABLE).update({
            "status":      "failure",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "result":      result,
            "error":       error,
        }).eq("run_id", execution_id).execute()
    try:
        _q()
    except Exception:
        logger.warning("[runs] failure-write failed for %s", execution_id, exc_info=True)


def _record_run_killed(execution_id: str, json_state, reason_code: str, detail: str,
                       duration_ms: int | None = None) -> None:
    """Fail a scheduled run whose task process died before it could write.

    Runs in the worker's parent process (the child is gone). It only moves a
    row that is still ``running``, so a finish or failure the task already
    wrote is never overwritten and the run keeps exactly one outcome.
    """
    if not (isinstance(json_state, dict) and json_state.get("schedule_id") and execution_id):
        return
    truth = run_truth.failed(reason_code, kind="scheduled", detail=detail)
    try:
        client = _supabase()
        # Keep what the run already recorded (the nested Ray job's identity).
        prior = (client.table(_SCHEDULED_RUNS_TABLE).select("result")
                 .eq("run_id", execution_id).execute())
        rows = getattr(prior, "data", None) or []
        result = dict((rows[0] or {}).get("result") or {}) if rows else {}
        result["run_truth"] = truth
        (client.table(_SCHEDULED_RUNS_TABLE).update({
            "status":      run_truth.legacy_status(truth["outcome"]),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": duration_ms,
            "result":      result,
            "error":       truth["reason"],
        })
         .eq("run_id", execution_id)
         .eq("status", "running")
         .execute())
    except Exception:
        logger.warning("[runs] killed-write failed for %s", execution_id, exc_info=True)


_LEDGER_KIND_BY_TASK_TYPE = {
    "execute": "analysis",            # a one-off run of the user's question; recurring runs become scheduled_run
    "sample_profile": "sampling",
    "training": "training",
    "start_inference": "deploy_endpoint",
    "stop_inference": "stop_endpoint",
}


def _is_one_off(task_schedule: Optional[dict]) -> bool:
    """A run-now or single absolute-time schedule, as opposed to a recurring one."""
    ts = task_schedule or {}
    st = str(ts.get("schedule_type") or "")
    if st == "relative":
        return int(ts.get("max_runs") or 0) == 1
    if st == "absolute":
        return int(ts.get("max_runs") or 1) == 1
    return False


def _ledger_kind(task_schedule: Optional[dict]) -> str:
    ts = task_schedule or {}
    task_type = str(ts.get("task_type") or "execute")
    if task_type == "execute" and not _is_one_off(ts):
        return "scheduled_run"
    return _LEDGER_KIND_BY_TASK_TYPE.get(task_type, "scheduled_run")


def _ledger_job_id(json_state: dict, execution_id: Optional[str]) -> Optional[str]:
    """The row this run writes: the chat turn's row when the turn handed its
    work here (ledger_job_id travels in the Celery state), else the Celery
    task id, which is a uuid."""
    return (json_state or {}).get("ledger_job_id") or execution_id


def _question_label(json_state: dict) -> Optional[str]:
    question = ""
    for m in reversed((json_state or {}).get("messages") or []):
        if isinstance(m, dict) and m.get("role") in ("human", "user"):
            question = str(m.get("content") or "")
            break
    q = " ".join(question.split("\n\n[Analysis context]", 1)[0].split())
    q = (q[:77] + "…") if len(q) > 80 else q
    return f"\u201c{q}\u201d" if q else None


def _record_ledger_start(json_state: dict, execution_id: Optional[str]) -> Optional[str]:
    """agent_task's first act: attach to the turn's row or start this run's own.
    Recurring runs carry no thread_id, so they never write into the chat."""
    try:
        from app.core import job_ledger
        job_id = _ledger_job_id(json_state, execution_id)
        if not job_id:
            return None
        if job_ledger.attach(job_id, celery_task_id=execution_id):
            return job_id
        ts = (json_state or {}).get("task_schedule") or {}
        one_off = _is_one_off(ts)
        return job_ledger.start(
            json_state.get("user_id"), _ledger_kind(ts), job_id=job_id, status="running", origin="celery",
            thread_id=json_state.get("thread_id") if one_off else None,
            session_id=json_state.get("session_id"), celery_task_id=execution_id,
            resource_type="schedule" if json_state.get("schedule_id") else None,
            resource_id=json_state.get("schedule_id"), label=_question_label(json_state),
        )
    except Exception:  # noqa: BLE001 - the ledger never fails the run
        logger.warning("[agent_task] ledger start failed", exc_info=True)
        return None


def _previous_run_succeeded(schedule_id: Optional[str], current_run_id: Optional[str]) -> Optional[bool]:
    """Did the schedule's previous run succeed? None when there was none or the
    table cannot be read (then the bell rings: silence must be earned)."""
    if not schedule_id:
        return None
    try:
        rows = (_supabase().table(_SCHEDULED_RUNS_TABLE).select("run_id,status,started_at")
                .eq("schedule_id", schedule_id).order("started_at", desc=True).limit(5).execute())
        for r in (getattr(rows, "data", None) or []):
            if r.get("run_id") == current_run_id:
                continue
            return str(r.get("status") or "") == "success"
        return None
    except Exception:  # noqa: BLE001
        logger.debug("[agent_task] previous run lookup failed for %s", schedule_id, exc_info=True)
        return None


def _fallback_bell(json_state: dict, kind: str, status: str, fail_reason: Optional[str], job_id: Optional[str]) -> None:
    """The bell without the ledger: same closed-vocabulary text, same ref."""
    try:
        import asyncio
        from app.core import job_ledger
        from app.services import notification_service
        job = job_ledger.Job(id=str(job_id or ""), user_id=str(json_state.get("user_id")), kind=kind, status=status,
                             fail_reason=fail_reason, thread_id=json_state.get("thread_id"),
                             label=_question_label(json_state))
        text = job_ledger.notification_text(job)
        asyncio.run(notification_service.create_notification(
            job.user_id, text["type"], text["title"], text["body"],
            thread_id=job.thread_id, ref=f"job:{job.id}" if job.id else json_state.get("schedule_id"),
            extra=text["extra"],
        ))
        logger.warning("[agent_task] ledger unavailable; bell rung directly for job %s (%s)", str(job_id)[:8], text["type"])
    except Exception:  # noqa: BLE001
        logger.warning("[agent_task] fallback bell failed", exc_info=True)


def _notify_job_finished(json_state: dict, final_state: Optional[dict], error: Optional[str] = None,
                         execution_id: Optional[str] = None) -> None:
    """The run's terminal transition in the job ledger: one bell, one chat note.

    Rules (lead's ruling 3): a one-off run always notifies; a recurring
    schedule notifies on every failure, and on success only for its first
    success and for a recovery after a failure, so a five-minute schedule
    stays quiet. The chat note goes only to a one-off run's thread. A result
    the output contract refused ran but did not answer the question: it fails
    with reason ``not_answered``. The raw error line goes to the ledger row,
    never into the notification.
    """
    try:
        from app.core import job_ledger
        json_state = json_state or {}
        ts = json_state.get("task_schedule") or {}
        task_type = str(ts.get("task_type") or "execute")
        user_id = json_state.get("user_id")
        if not user_id:
            return
        one_off = _is_one_off(ts)
        job_id = _ledger_job_id(json_state, execution_id)
        if task_type == "training":
            tr = (final_state or {}).get("training_result") if isinstance(final_state, dict) else None
            if isinstance(tr, dict) and tr.get("status") == "submitted":
                # Submitted to Ray, not finished: the poll chain
                # (app/infra/training_tasks.py) finishes this row and rings
                # the bell when the RayJob ends.
                return
        if error is None:
            status, err = _run_status_from_final(final_state or {}, task_type=task_type)
            ok = status == "success"
            error_line = None if ok else (str(err) if err else None)
        else:
            ok, error_line = False, str(error)
        refused = ((final_state or {}).get("execution_result") or {}).get("status") == "refused"
        notify = True
        if task_type == "execute" and not one_off:
            notify = job_ledger.scheduled_run_should_notify(
                one_off=False, succeeded=ok,
                previous_succeeded=_previous_run_succeeded(json_state.get("schedule_id"), execution_id))
        if job_ledger.get(job_id) is None:
            # A run that never recorded itself (an inline run-now, an old message).
            _record_ledger_start(json_state, execution_id)
        status = "succeeded" if ok else "failed"
        fail_reason = None if ok else ("not_answered" if refused else "failed")
        res = job_ledger.finish(
            job_id, status, fail_reason=fail_reason, error_line=error_line,
            notify=notify, chat_note=one_off and bool(json_state.get("thread_id")),
        )
        if res.job is None and notify:
            # The ledger could not be read or written (Supabase down, no env):
            # that must not silence the bell. Ring directly, with the same
            # text the ledger would have used; notification_service's ref
            # dedupe is the only net left, which is what it was before.
            _fallback_bell(json_state, _ledger_kind(ts), status, fail_reason, job_id)
            return
        logger.info("[agent_task] job %s %s: notified=%s note=%s", str(job_id)[:8],
                    "succeeded" if ok else ("not answered" if refused else "failed"),
                    bool(res.notification_id), res.note_queued)
    except Exception:
        logger.warning("[agent_task] completion notification failed", exc_info=True)


def _finish_killed_job(execution_id: str, json_state, fail_reason: str, detail: str) -> None:
    """A task process that died never reached _notify_job_finished; the parent
    worker ends its ledger row (a row the task already ended is left alone)."""
    if not isinstance(json_state, dict):
        return
    try:
        from app.core import job_ledger
        job_id = _ledger_job_id(json_state, execution_id)
        if job_ledger.get(job_id) is None:
            _record_ledger_start(json_state, execution_id)
        ts = json_state.get("task_schedule") or {}
        one_off = _is_one_off(ts)
        job_ledger.finish(job_id, "failed", fail_reason=fail_reason, error_line=detail,
                          chat_note=one_off and bool(json_state.get("thread_id")))
    except Exception:  # noqa: BLE001
        logger.warning("[agent_task] ledger finish for a killed task failed", exc_info=True)


class _ScheduledRunRequest(Request):
    """Worker-side request that records runs whose process was killed.

    A hard time limit or a lost worker (OOM kill, segfault) ends the child
    process, so nothing in agent_task runs; without this the row stays
    ``running`` forever.
    """

    def _scheduled_state(self):
        args = self.args or ()
        return (self.kwargs or {}).get("json_state") or (args[0] if args else None)

    def _elapsed_ms(self):
        start = getattr(self, "time_start", None)
        return int((time.time() - start) * 1000) if start else None

    def on_timeout(self, soft, timeout):
        super().on_timeout(soft, timeout)
        if not soft:
            _record_run_killed(
                self.id, self._scheduled_state(), "timeout",
                f"the {timeout}s hard time limit killed the task", self._elapsed_ms(),
            )
            _finish_killed_job(self.id, self._scheduled_state(), "timed_out",
                               f"the {timeout}s hard time limit killed the task")

    def on_failure(self, exc_info, send_failed_event=True, return_ok=False):
        super().on_failure(exc_info, send_failed_event=send_failed_event, return_ok=return_ok)
        exc = getattr(exc_info, "exception", None)
        exc = getattr(exc, "exc", exc)  # billiard's ExceptionWithTraceback wrapper
        if isinstance(exc, WorkerLostError):
            _record_run_killed(
                self.id, self._scheduled_state(), "worker_lost", str(exc), self._elapsed_ms(),
            )
            _finish_killed_job(self.id, self._scheduled_state(), "failed", str(exc))


class _ScheduledRunTask(Task):
    Request = _ScheduledRunRequest


@celery_app.task(base=_ScheduledRunTask)
def agent_task(json_state: dict) -> None:
    schedule_id  = (json_state or {}).get("schedule_id")
    execution_id = getattr(getattr(current_task, "request", None), "id", None)
    _t0 = time.perf_counter()

    if schedule_id and execution_id:
        _record_run_start(schedule_id, execution_id, json_state)
    _record_ledger_start(json_state, execution_id)

    try:
        if schedule_id and execution_id:
            with scheduled_run_context(
                schedule_id,
                execution_id,
                ray_job_callback=_record_ray_job_submission,
            ):
                final_state = _run_agent_task(json_state)
        else:
            final_state = _run_agent_task(json_state)
    except Exception as exc:
        if schedule_id and execution_id:
            _record_run_failure(
                schedule_id,
                execution_id,
                exc,
                _t0,
                scheduled_state=json_state,
            )
        _notify_job_finished(json_state, None, error=str(exc), execution_id=execution_id)
        raise

    if schedule_id and execution_id:
        _record_run_finish(
            schedule_id,
            execution_id,
            final_state,
            _t0,
            scheduled_state=json_state,
        )
    _notify_job_finished(json_state, final_state, execution_id=execution_id)
    # A run that failed, or did nothing, is a FAILURE in Celery too: returning
    # its state made the task SUCCESS, and every reader of the task state
    # (the scheduler's "ran successfully", the run history) believed it. The
    # ledger row and the bell above already carry the failure; this only makes
    # Celery's own state agree with them.
    task_type = str(((json_state or {}).get("task_schedule") or {}).get("task_type") or "execute")
    run_status, run_error = _run_status_from_final(final_state, task_type=task_type)
    if run_status == "failure":
        raise ScheduledRunFailed(scheduled_failure_message(final_state, task_type, run_error))
    return final_state



def _run_agent_task(json_state: dict) -> dict:
    if not isinstance(json_state, dict):
        raise TypeError("json_state must be a dictionary")

    print(
        f"[agent_task] ENTERED task_type={json_state.get('task_schedule')}",
        flush=True,
    )
    logger.info("[agent_task] ENTERED")

    statistics = {
        "start": datetime.now(
            timezone.utc
        ).timestamp()
    }
    start_time = time.perf_counter()

    state: ETLState = json_state.copy()

    # ---------------------------------------------------------
    # Fallback execution routing
    # ---------------------------------------------------------
    file_size = int(
        state.get("file_size_bytes") or 0
    )
    cloud_uri = str(
        state.get("data_source_location_cloud") or ""
    ).strip()

    ray_threshold = 1 * 1024 * 1024 * 1024
    fidelity = str(
        state.get("analysis_fidelity") or ""
    ).strip()

    has_explicit_mode = bool(
        str(state.get("execution_mode") or "").strip()
    )

    if not has_explicit_mode:
        if cloud_uri and file_size >= ray_threshold:
            state["execution_mode"] = "k8s-ray"

            logger.warning(
                "[agent_task] fallback routing "
                "file_size=%.2fGB >= 1GB -> k8s-ray",
                file_size / (1024 ** 3),
            )

        elif cloud_uri and file_size > 0:
            state["execution_mode"] = "local"

            logger.info(
                "[agent_task] fallback routing "
                "file_size=%.2fGB < 1GB -> local",
                file_size / (1024 ** 3),
            )
    else:
        logger.info(
            "[agent_task] honoring execution_mode=%s "
            "analysis_fidelity=%s",
            state.get("execution_mode"),
            fidelity or "unset",
        )

    schedule_data = (
        state.pop("task_schedule", None)
        or {"task_type": "execute"}
    )
    task_type = schedule_data.get("task_type")

    print(
        f"[agent_task] task_type={task_type} "
        f"execution_mode={state.get('execution_mode')}",
        flush=True,
    )

    # ---------------------------------------------------------
    # Background sampling
    # ---------------------------------------------------------
    if task_type == "sample_profile":
        from app.agents.sampling_async import (
            run_background_sampling,
        )

        logger.info(
            "[agent_task] Running background sampling "
            "for dataset=%s",
            state.get("dataset_id"),
        )

        result = run_background_sampling(state)

        final_state = (
            result
            if isinstance(result, dict)
            else {"result": result}
        )

    # ---------------------------------------------------------
    # Scheduled analysis execution
    # ---------------------------------------------------------
    elif task_type == "execute":
        state["messages"] = (
            convert_message_dicts_to_objects(
                state.get("messages") or []
            )
        )

        execution_mode = state.get("execution_mode") or "local"
        # "pod" (default) = k8s executor deployment; "local" = run in this worker (dev).
        scheduled_executor = os.getenv("AVALOKA_SCHEDULED_EXECUTOR", "pod").strip().lower()

        if execution_mode == "k8s-ray":
            state = execution_agent.execution_agent_node_ray(state)
        elif state.get("deploy_on_k8s"):
            state = execution_agent.execution_agent_node(state)
        elif scheduled_executor == "local":
            from app.agents.replan import run_scheduled_local

            # The replan loop's data steps, with no one to ask: a decision
            # it needs ends the run with the question (app/agents/replan.py).
            state = run_scheduled_local(state, execution_agent.execution_agent_node_local)
        else:
            state = execution_agent.execution_agent_node_scheduled_pod(state)

        state["messages"] = (
            convert_message_objects_to_dicts(
                state.get("messages") or []
            )
        )

        final_state = state

        # Inline a successful output so the API can access the
        # worker's result even when it has a different filesystem.
        execution_result = (
            final_state.get("execution_result") or {}
        )
        execution_status = str(
            execution_result.get("status", "")
        ).lower()

        if (
            execution_status in {"success", "succeeded"}
            and not final_state.get("output_file_data")
        ):
            output_path = final_state.get(
                "output_location"
            )

            if (
                output_path
                and os.path.isfile(output_path)
                and os.path.getsize(output_path) > 0
            ):
                import base64

                with open(output_path, "rb") as output_file:
                    raw_output = output_file.read()

                final_state["output_file_data"] = {
                    "filename": os.path.basename(
                        output_path
                    ),
                    "content": (
                        "data:text/csv;base64,"
                        + base64.b64encode(
                            raw_output
                        ).decode("utf-8")
                    ),
                    "size": len(raw_output),
                }

        # Output contract (MAJ-030/MAJ-031): a result that does not hold the
        # requested measure, groups and aggregation is not recorded as the
        # answer. Ray runs were checked by the Ray node already.
        final_state = execution_agent.apply_scheduled_output_contract(final_state)

    # ---------------------------------------------------------
    # Scheduled training
    # ---------------------------------------------------------
    elif task_type == "training":
        state["messages"] = (
            convert_message_dicts_to_objects(
                state.get("messages") or []
            )
        )
        state["training_scheduled"] = True

        from app.agents.model_training_agent import (
            model_training_agent_node,
        )

        logger.info(
            "[agent_task] Running scheduled training "
            "directly via MTA"
        )

        final_state = model_training_agent_node(
            state
        )

        # Register the model and list its endpoint ready-on-demand. Owned by
        # the infra layer (app/infra/training_tasks); never raises.
        from app.infra import training_tasks

        final_state = training_tasks.on_training_finished(final_state)

        final_state["messages"] = (
            convert_message_objects_to_dicts(
                final_state.get("messages") or []
            )
        )

    # ---------------------------------------------------------
    # Scheduled inference service action
    # ---------------------------------------------------------
    elif task_type in {
        "start_inference",
        "stop_inference",
    }:
        state["messages"] = (
            convert_message_dicts_to_objects(
                state.get("messages") or []
            )
        )

        # These used to re-enter the MTA graph node in the worker; the infra
        # layer now owns them and writes the endpoint state to Postgres.
        from app.infra import training_tasks

        logger.info(
            "[agent_task] Running scheduled inference "
            "service operation"
        )

        final_state = training_tasks.run_scheduled_service_action(
            state, schedule_data
        )

        final_state["messages"] = (
            convert_message_objects_to_dicts(
                final_state.get("messages") or []
            )
        )

    else:
        raise ValueError(
            f"Unsupported scheduled task type: {task_type}"
        )

    statistics["time_spent"] = (
        time.perf_counter() - start_time
    )
    statistics["end"] = datetime.now(
        timezone.utc
    ).timestamp()

    final_state["task_run_statistics"] = statistics

    execution_result = (
        final_state.get("execution_result") or {}
    )

    logger.info(
        "[agent_task] FINISHED task_type=%s status=%s",
        task_type,
        execution_result.get("status"),
    )

    return final_state

@celery_app.task(name="app.core.celery_app.execution_agent_task", base=_ScheduledRunTask)
def execution_agent_task(json_state: dict) -> None:
    """Alias for agent_task — kept for backward compat with old Redis schedule entries."""
    return agent_task(json_state)
    
# ---------------------------------------------------------
# Per-user Ray clusters: delete the idle ones
# ---------------------------------------------------------
# Runs only when RAY_PER_USER_CLUSTERS=1 (app/infra/user_ray_clusters.py).
# Registered here so every worker has it without an extra import.

# ignore_result: housekeeping nobody reads; a stored result every few minutes
# would only fill the result store.
@celery_app.task(name="app.core.celery_app.reap_idle_user_ray_clusters", ignore_result=True)
def reap_idle_user_ray_clusters() -> dict:
    from app.infra import user_ray_clusters
    return user_ray_clusters.reap_idle()


# ---------------------------------------------------------
# Task results past retention: delete them daily
# ---------------------------------------------------------
# ignore_result, so the purge never adds rows of its own to the table it purges.

@celery_app.task(name="app.core.celery_app.purge_celery_task_results", ignore_result=True)
def purge_celery_task_results() -> dict:
    return celery_results.purge_expired_results()


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "purge-celery-task-results": {
        "task": "app.core.celery_app.purge_celery_task_results",
        "schedule": crontab(
            minute=int(os.getenv("CELERY_RESULT_PURGE_MINUTE", "17")),
            hour=int(os.getenv("CELERY_RESULT_PURGE_HOUR", "3")),
        ),
    },
}


if os.getenv("RAY_PER_USER_CLUSTERS", "").strip().lower() in ("1", "true", "yes"):
    celery_app.conf.beat_schedule = {
        **(celery_app.conf.beat_schedule or {}),
        "reap-idle-user-ray-clusters": {
            "task": "app.core.celery_app.reap_idle_user_ray_clusters",
            "schedule": float(os.getenv("RAY_USER_CLUSTER_REAP_EVERY_S", "300")),
        },
    }


# ---------------------------------------------------------
# Cost and hygiene reapers (app/infra/ray_reaper.py): the model server sleeps
# after 2 h idle, the shared RayCluster is torn down after 2 h without a job,
# and legacy per-job leftovers are deleted hourly. Celery beat, not CronJobs.
# ---------------------------------------------------------

@celery_app.task(name="app.core.celery_app.reap_idle_model_server")
def reap_idle_model_server() -> dict:
    from app.infra import ray_reaper
    return ray_reaper.reap_idle_model_server()


@celery_app.task(name="app.core.celery_app.reap_idle_ray_cluster")
def reap_idle_ray_cluster() -> dict:
    from app.infra import ray_reaper
    return {"deleted": ray_reaper.reap_idle_ray_cluster()}


@celery_app.task(name="app.core.celery_app.reap_orphan_ray")
def reap_orphan_ray() -> dict:
    from app.infra import ray_reaper
    return {"acted": ray_reaper.reap_orphan_ray()}


@celery_app.task(name="app.core.celery_app.reap_legacy_trainer_clusters")
def reap_legacy_trainer_clusters() -> dict:
    """Per-job RayClusters on the trainer GKE cluster (opt-in legacy path): expired,
    over-age or stuck in ImagePullBackOff. Report-only until RAY_LEGACY_REAPER_DRY_RUN=0."""
    from app.agents.mta_v2.gcp import cluster_guard
    return cluster_guard.reap_remote()


@celery_app.task(name="app.core.celery_app.resume_stale_training_polls")
def resume_stale_training_polls() -> dict:
    from app.infra import training_tasks
    return {"resumed": training_tasks.resume_stale_training_polls()}


if os.getenv("AVALOKA_REAPERS", "1").strip().lower() not in ("0", "false", "no"):
    celery_app.conf.beat_schedule = {
        **(celery_app.conf.beat_schedule or {}),
        "reap-idle-model-server": {
            "task": "app.core.celery_app.reap_idle_model_server",
            "schedule": float(os.getenv("MODEL_SERVER_REAP_EVERY_S", "300")),
        },
        "reap-idle-ray-cluster": {
            "task": "app.core.celery_app.reap_idle_ray_cluster",
            "schedule": float(os.getenv("RAY_IDLE_REAP_EVERY_S", "300")),
        },
        "reap-orphan-ray": {
            "task": "app.core.celery_app.reap_orphan_ray",
            "schedule": float(os.getenv("RAY_ORPHAN_REAP_EVERY_S", "3600")),
        },
        "reap-legacy-trainer-clusters": {
            "task": "app.core.celery_app.reap_legacy_trainer_clusters",
            "schedule": float(os.getenv("RAY_LEGACY_REAP_EVERY_S", "600")),
        },
        "resume-stale-training-polls": {
            "task": "app.core.celery_app.resume_stale_training_polls",
            "schedule": float(os.getenv("AVALOKA_RESUME_POLLS_EVERY_S", "300")),
        },
    }


def _logs_from_final(final: dict) -> list:
    """Assemble a run log (list of lines) from a finished agent state so the
    UI can show execution logs instead of the output table."""
    if not isinstance(final, dict):
        return []
    lines: list = []

    stats = final.get("task_run_statistics") or {}
    if stats.get("start"):
        lines.append(f"[start] {datetime.fromtimestamp(stats['start'], timezone.utc).isoformat()}")

    er = final.get("execution_result") or {}
    if er.get("status"):
        lines.append(f"[execution] status={er.get('status')}")
    # Adjust these keys to whatever execution_agent_node_local/_ray actually
    # captures (stdout/stderr from the generated-code subprocess, etc.).
    for k in ("command", "stdout", "logs", "stderr", "message", "error", "traceback"):
        v = er.get(k)
        if v:
            lines.append(f"[{k}] {v}")

    try:
        for m in convert_message_dicts_to_objects(final.get("messages") or []):
            if isinstance(m, AIMessage) and str(m.content).strip():
                lines.append(f"[assistant] {m.content}")
    except Exception:
        pass

    for _k in ("configure_inference_error", "stop_inference_error", "inference_error", "training_error"):
        if final.get(_k):
            lines.append(f"[{_k}] {final[_k]}")
    for _k in ("configure_inference_traceback", "stop_inference_traceback"):
        if final.get(_k):
            lines.append(f"[traceback] {final[_k]}")

    if stats.get("time_spent") is not None:
        lines.append(f"[duration] {stats['time_spent']:.2f}s")
    if stats.get("end"):
        lines.append(f"[end] {datetime.fromtimestamp(stats['end'], timezone.utc).isoformat()}")
    return lines
