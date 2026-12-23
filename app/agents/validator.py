# validator.py
import ast
import json
import logging
import re
from typing import Any
from langchain_core.messages import SystemMessage, HumanMessage
from app.core.inference import build_chat_model
from app.agents.state import CodingAgentState
from app.agents.blueprint_contract import (
    BlueprintContract,
    ContractError,
    code_reads_own_data,
    evaluate_contract,
    format_violations,
)
from app.agents.logical_review_verdict import (
    LogicalReviewDecision,
    record_logical_verdict,
)
from avaloka.io.schema import validate_complex_loader_code
import os
STRICT_LOGIC_ENV = "AVALOKA_STRICT_LOGIC_VALIDATION"
# Incomplete results are sent back to the coder (default on), but only while
# the coder has had at most this many attempts, so a flaky reviewer can cost
# one extra round, never a loop. Soft flags of any other kind still pass.
INCOMPLETE_OUTPUT_ENV = "AVALOKA_BLOCK_INCOMPLETE_OUTPUT"
INCOMPLETE_OUTPUT_MAX_ATTEMPTS = int(os.getenv("AVALOKA_INCOMPLETE_OUTPUT_MAX_ATTEMPTS", "2"))
logger = logging.getLogger(__name__)
from app.core.model_config import resolve as resolve_model
from app.core.model_fallback import attach_fallback
from app.core.log_utils import describe_response

_validator_api_key = (os.environ.get("GROQ_API_KEY_CODING_AGENT")
              or os.environ.get("GROQ_API_KEY"))
# The gate must not run on the small tier. model_config names the model below,
# but only the Groq path reads groq_model: on every other provider the tier,
# not the table, decides the model, so the tier has to say "large" too.
validator_llm = build_chat_model(
    role="coding",
    agent="VALIDATOR",
    tier="large",
    temperature=0.0,
    groq_model=resolve_model("validator"),
    groq_api_key=_validator_api_key,
)


class SafetyGuardrailError(Exception):
    pass


class InteractiveInputVisitor(ast.NodeVisitor):
    """Detect code that would block unattended execution by waiting for input."""

    def __init__(self):
        self.errors: list[str] = []

    def _add_error(self, message: str):
        if message not in self.errors:
            self.errors.append(message)

    def visit_Call(self, node: ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id == "input":
            self._add_error(
                f"SafetyError on line {node.lineno}: input() is not allowed in generated code."
            )
        elif isinstance(func, ast.Attribute) and func.attr in {"getpass", "read", "readline", "readlines"}:
            value = func.value
            if isinstance(value, ast.Name) and value.id in {"getpass", "stdin"}:
                self._add_error(
                    f"SafetyError on line {node.lineno}: interactive stdin/getpass reads are not allowed."
                )
            elif (
                isinstance(value, ast.Attribute)
                and isinstance(value.value, ast.Name)
                and value.value.id == "sys"
                and value.attr == "stdin"
            ):
                self._add_error(
                    f"SafetyError on line {node.lineno}: sys.stdin reads are not allowed."
                )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr == "stdin":
            self._add_error(
                f"SafetyError on line {node.lineno}: sys.stdin reads are not allowed."
            )
        self.generic_visit(node)


def _find_interactive_input_errors(code: str) -> list[str]:
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return []
    visitor = InteractiveInputVisitor()
    visitor.visit(tree)
    return visitor.errors


_WEEKDAY_VALUE_TERMS = {
    "monday",
    "mon",
    "tuesday",
    "tue",
    "wednesday",
    "wed",
    "thursday",
    "thu",
    "friday",
    "fri",
    "saturday",
    "sat",
    "sunday",
    "sun",
}


def _prompt_has_explicit_weekday(prompt: str) -> bool:
    lowered = (prompt or "").lower()
    return any(re.search(rf"\b{re.escape(value)}\b", lowered) for value in _WEEKDAY_VALUE_TERMS)


def _find_assumed_weekday_errors(code: str, user_prompt: str) -> list[str]:
    lowered_prompt = (user_prompt or "").lower()
    # "per day" / "each day" / "group by day" is aggregation phrasing, not a
    # filter with a missing value; weekday literals (e.g. ordering lists) are
    # legitimate there.
    distributive_day = re.search(
        r"\b(?:per|each|every|group(?:ed)?\s+by)\s+(?:day|weekday|week day)\b",
        lowered_prompt,
    )
    asks_for_weekday_filter = (
        re.search(r"\b(filter|where|only|keep|include|return)\b", lowered_prompt)
        and re.search(r"\b(day|weekday|week day)\b", lowered_prompt)
        and not distributive_day
        and not _prompt_has_explicit_weekday(lowered_prompt)
    )
    if not asks_for_weekday_filter:
        return []

    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return []

    errors: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value.strip().lower()
            if value in _WEEKDAY_VALUE_TERMS:
                errors.append(
                    f"SafetyError on line {node.lineno}: generated code assumed weekday '{node.value}' "
                    "without the user providing that value."
                )
    return errors


def validate_join_safety(df_a_metadata: dict, df_b_metadata: dict, join_type: str, max_allowed_rows: int = 1000000):
    if join_type != 'cross':
        return
    
    n = df_a_metadata.get('row_count')
    m = df_b_metadata.get('row_count')
    
    if n is None or m is None:
        raise SafetyGuardrailError(
            "A cross join was attempted but dataset row counts are unknown. "
            "To prevent an OOM (Out of Memory) crash, cross joins are strictly blocked. "
            "Please refine your logic to avoid cross joins and use a specific join key."
        )
        
    result_rows = n * m
    if result_rows > max_allowed_rows:
        raise SafetyGuardrailError(
            f"A cross join between {n} rows and {m} rows will yield {result_rows} rows, "
            f"exceeding the maximum allowed of {max_allowed_rows}. "
            "This will cause an OOM crash. Please refine your logic to avoid a cross join."
        )

def check_join_keys(df_a_schema: list, df_b_schema: list, provided_keys: list):
    for key in provided_keys:
        if key not in df_a_schema or key not in df_b_schema:
             raise SafetyGuardrailError(f"Join key '{key}' not found in either dataset schema.")


def _is_numeric_dtype(dtype: str) -> bool:
    d = str(dtype).lower()
    return any(tok in d for tok in ["int", "float", "double", "decimal", "number"])


def _is_string_like_dtype(dtype: Any) -> bool:
    d = str(dtype).lower()
    return any(tok in d for tok in ["object", "string", "str", "category"])


def _is_numeric_literal(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class StrAccessorOnDfVisitor(ast.NodeVisitor):
    """
    Flags df['col'].str.... when schema says col is numeric.
    This catches the exact crash you're seeing.
    """
    def __init__(self, schema: dict[str, Any]):
        self.schema = schema or {}
        self.errors: list[str] = []

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def visit_Attribute(self, node: ast.Attribute):
        # Match: (df['col']).str
        if node.attr == "str" and isinstance(node.value, ast.Subscript):
            sub = node.value
            if isinstance(sub.value, ast.Name) and sub.value.id == "df":
                col = self._extract_str_key(sub.slice)
                if col:
                    dtype = self.schema.get(col)
                    if _is_numeric_dtype(dtype):
                        self.errors.append(
                            f"SemanticError on line {node.lineno}: df[{col!r}] is numeric ({dtype}); "
                            f"do not use .str on it. Use pd.to_numeric(df[{col!r}], errors='coerce') "
                            f"or cast to string first (df[{col!r}].astype(str).str...)."
                        )
        self.generic_visit(node)

def _coerce_message_content(content: Any) -> str:
    """Normalize LangChain message content into a plain string."""
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(item.get("text", ""))
            else:
                parts.append(str(item))
        return "".join(parts)

    return str(content)


def _extract_json_dict(text: str) -> dict | None:
    """Best-effort extraction of a JSON object from arbitrary text."""
    stripped = text.strip()
    if not stripped:
        return None

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = stripped[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            return None
    return None

def syntactic_validator_node(state: CodingAgentState) -> dict:
    """Checks for valid Python syntax using the built-in compile() function."""
    logger.info("--- Checking Syntax ---")
    logger.info(f"--- CODE TO VALIDATE ---\n{state.get('generated_code')}\n")
    code = state.get("generated_code")
    if not code:
         logger.warning("❌ No code found to validate.")
         # Return error state immediately if no code
         return {
            "syntax_error": True,
            "code_validation_feedback": "No code was generated."
         }

    try:
        # Use compile() to check syntax without execution
        # '<string>' is a placeholder filename for error messages
        # 'exec' mode checks syntax for a sequence of statements
        compile(code, '<string>', 'exec')
        interactive_errors = _find_interactive_input_errors(code)
        if interactive_errors:
            feedback = (
                "\n".join(interactive_errors)
                + "\nGenerated code runs unattended. Ask the user for clarification before coding, "
                "or raise ValueError for missing required values; do not use interactive input."
            )
            logger.warning("❌ Interactive input guardrail violation: %s", feedback)
            return {
                "syntax_error": True,
                "code_validation_feedback": feedback,
            }
        assumed_weekday_errors = _find_assumed_weekday_errors(code, state.get("user_prompt", ""))
        if assumed_weekday_errors:
            feedback = (
                "\n".join(assumed_weekday_errors)
                + "\nAsk the user which weekday/day to use instead of choosing one."
            )
            logger.warning("❌ Assumed weekday guardrail violation: %s", feedback)
            return {
                "syntax_error": True,
                "code_validation_feedback": feedback,
            }
        logger.info("✅ Syntax is valid (compilable).")
        return {"syntax_error": False}
    except (SyntaxError, ValueError) as e: # Catch compile-time errors
        logger.warning(f"❌ Invalid Syntax or Compile Error: {e}")
        # An odd number of ``` fences in the coder's raw answer means it was cut
        # off mid-script. Say so: "fix the syntax" makes the retry resend the
        # same oversized script and get cut off again.
        raw = str(state.get("llm_raw_response") or "")
        if raw.count("```") % 2 == 1:
            feedback = (
                f"Your script was cut off before it was finished (output limit reached; {e}). "
                "Write a shorter complete script: do not copy the schema or column/dtype lists "
                "into the code, loop over columns instead of repeating blocks, keep comments minimal, "
                "and make sure the script ends with the __main__ block."
            )
        else:
            feedback = f"SyntaxError or CompileError: {e}. Please fix the Python syntax/structure."
        return {
            "syntax_error": True,
            "code_validation_feedback": feedback,
        }
    except Exception as e: # Catch unexpected errors during compile check
        logger.error(f"❌ Unexpected error during syntax check: {e}")
        return {
            "syntax_error": True,
            "code_validation_feedback": f"Unexpected validation error: {e}. Cannot check syntax."
        }

class DataFrameColumnVisitor(ast.NodeVisitor):
    """AST visitor to find invalid column access on df, allowing new columns created in code."""
    def __init__(self, schema_columns: set[str]):
        self.schema_columns = set(schema_columns)
        self.created_columns: set[str] = set()
        self.errors: list[str] = []

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def _record_created_col(self, target):
        if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and target.value.id == "df":
            col = self._extract_str_key(target.slice)
            if col:
                self.created_columns.add(col)

    def visit_Assign(self, node: ast.Assign):
        for t in node.targets:
            self._record_created_col(t)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign):
        self._record_created_col(node.target)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign):
        self._record_created_col(node.target)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        if isinstance(node.value, ast.Name) and node.value.id == "df":
            col = self._extract_str_key(node.slice)
            ctx = getattr(node, "ctx", None)
            is_read = (ctx is None) or isinstance(ctx, ast.Load)
            if col and is_read:
                if col not in self.schema_columns and col not in self.created_columns:
                    self.errors.append(
                        f"SemanticError on line {node.lineno}: Column '{col}' not in schema."
                    )
        self.generic_visit(node)

class JoinSafetyVisitor(ast.NodeVisitor):
    """AST visitor to intercept and validate merge/join operations to prevent OOM errors."""
    def __init__(self, schemas: dict, metadata: list):
        self.schemas = schemas
        self.metadata = metadata
        self.errors: list[str] = []

    def visit_Call(self, node: ast.Call):
        is_merge_call = False
        join_type = 'inner'
        provided_keys = []

        # Extract keyword arguments
        kwargs = {}
        for kw in node.keywords:
            if kw.arg:
                if isinstance(kw.value, ast.Constant):
                    kwargs[kw.arg] = kw.value.value
                elif isinstance(kw.value, ast.List):
                    kwargs[kw.arg] = [el.value for el in kw.value.elts if isinstance(el, ast.Constant)]

        if isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == 'pd' and node.func.attr == 'merge':
                is_merge_call = True
            elif node.func.attr in ('merge', 'join'):
                is_merge_call = True

        if is_merge_call:
            join_type = kwargs.get('how', None)
            
            # Check positional arguments for 'how'
            if join_type is None:
                is_pd_merge = isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == 'pd'
                how_idx = 2 if is_pd_merge else 1
                if len(node.args) > how_idx and isinstance(node.args[how_idx], ast.Constant):
                    join_type = node.args[how_idx].value
                    
            if join_type is None:
                join_type = 'inner'

            if 'on' in kwargs:
                on_val = kwargs['on']
                provided_keys = on_val if isinstance(on_val, list) else [on_val]
            
            try:
                # We attempt to find the metadata. For a static AST, accurately mapping variables to
                # datasets is complex, so we will use a conservative global check for cross joins.
                # If there are multiple datasets, we just check if any combination exceeds the limit,
                # or if row counts are missing, we block the cross join outright.
                if join_type == 'cross':
                    # Find max row counts among all datasets in metadata
                    max_n = None
                    if self.metadata:
                        for ds in self.metadata:
                            rc = ds.get('row_count')
                            if rc is not None:
                                max_n = max(max_n, rc) if max_n is not None else rc
                                
                    if max_n is not None:
                        validate_join_safety({'row_count': max_n}, {'row_count': max_n}, join_type)
                    else:
                        # Missing row counts, triggers strict block
                        validate_join_safety({}, {}, join_type)
                        
                if provided_keys:
                    all_columns = set(self.schemas.keys())
                    for ds in self.metadata or []:
                        if not isinstance(ds, dict):
                            continue
                        cols = ds.get('columns')
                        if isinstance(cols, list):
                            all_columns.update(str(c) for c in cols)
                        ds_schema = ds.get('schema')
                        if isinstance(ds_schema, dict):
                            all_columns.update(str(c) for c in ds_schema.keys())
                    all_columns = list(all_columns)
                    check_join_keys(all_columns, all_columns, provided_keys)
                    
            except SafetyGuardrailError as e:
                self.errors.append(f"SemanticError on line {node.lineno}: {str(e)}")

        self.generic_visit(node)


class NumericColumnStringComparisonVisitor(ast.NodeVisitor):
    """
    Flags comparisons like df['numeric_col'] == '6' 
    where the column is numeric but compared to a string literal.
    """
    def __init__(self, schema: dict[str, Any]):
        self.schema = schema or {}
        self.errors: list[str] = []

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def visit_Compare(self, node: ast.Compare):
        # Match: df['col'] == 'some_string' or 'some_string' == df['col']
        left = node.left
        comparators = node.comparators

        operands = [left] + comparators
        for i in range(len(operands) - 1):
            op_left, op_right = operands[i], operands[i+1]

            # Find which operand is the df subscript and which is the constant
            df_sub, const_val_node = None, None
            if isinstance(op_left, ast.Subscript) and isinstance(op_left.value, ast.Name) and op_left.value.id == 'df':
                df_sub, const_val_node = op_left, op_right
            elif isinstance(op_right, ast.Subscript) and isinstance(op_right.value, ast.Name) and op_right.value.id == 'df':
                df_sub, const_val_node = op_right, op_left

            if df_sub and const_val_node:
                col = self._extract_str_key(df_sub.slice)
                if col and _is_numeric_dtype(self.schema.get(col)):
                    # Any string literal compared to a numeric column yields an
                    # empty filter. Numeric-looking strings are usually rewritten
                    # by NumericStringComparisonFixer before we get here; if one
                    # slips through, or the string is non-numeric (which the fixer
                    # cannot auto-convert), flag it so the coder retries.
                    if isinstance(const_val_node, ast.Constant) and isinstance(const_val_node.value, str):
                        if const_val_node.value.replace('.', '', 1).isdigit():
                            self.errors.append(
                                f"SemanticError on line {node.lineno}: "
                                f"Column '{col}' is numeric ({self.schema.get(col)}) but is being compared to "
                                f"a string literal '{const_val_node.value}'. This will likely result in an empty filter. "
                                f"Use a numeric comparison instead: df['{col}'] == {const_val_node.value}"
                            )
                        else:
                            self.errors.append(
                                f"SemanticError on line {node.lineno}: "
                                f"Column '{col}' is numeric ({self.schema.get(col)}) but is being compared to "
                                f"the non-numeric string literal '{const_val_node.value}'. This comparison can never "
                                f"match and will silently produce an empty result. Compare against a numeric value, "
                                f"or map the label to its numeric encoding first."
                            )
        self.generic_visit(node)


_NUMERIC_ASTYPE_NAMES = frozenset({
    "int", "float", "complex", "number", "numeric", "int8", "int16", "int32", "int64",
    "uint8", "uint16", "uint32", "uint64", "float16", "float32", "float64", "double",
    "Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64",
    "Float32", "Float64",
})
# Methods that keep a numeric Series numeric: pd.to_numeric(...).fillna(0) is still numeric.
_NUMERIC_PRESERVING_METHODS = frozenset({
    "fillna", "round", "clip", "abs", "dropna", "copy", "interpolate", "ffill", "bfill",
})


def _is_numeric_astype_arg(node: ast.AST) -> bool:
    """int / float / np.int64 / 'float64' / 'Int64' as an astype() argument."""
    if isinstance(node, ast.Name):
        return node.id in _NUMERIC_ASTYPE_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in _NUMERIC_ASTYPE_NAMES or node.attr.capitalize() in _NUMERIC_ASTYPE_NAMES
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value in _NUMERIC_ASTYPE_NAMES or node.value.lower() in _NUMERIC_ASTYPE_NAMES
    return False


def _is_numeric_coercion(node: ast.AST) -> bool:
    """Does this expression produce a numeric Series? pd.to_numeric(...),
    x.astype(int|float), x.apply(pd.to_numeric), possibly followed by a
    numeric-preserving method such as .fillna(0). A lambda is judged by its body."""
    if isinstance(node, ast.Lambda):
        return _is_numeric_coercion(node.body)
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else None)
    if name == "to_numeric":
        return True
    if name == "astype" and node.args:
        return _is_numeric_astype_arg(node.args[0])
    if name in {"apply", "transform", "map"} and node.args:
        arg = node.args[0]
        arg_name = arg.attr if isinstance(arg, ast.Attribute) else (arg.id if isinstance(arg, ast.Name) else None)
        return arg_name in {"to_numeric", "int", "float"} or _is_numeric_coercion(arg)
    if name in _NUMERIC_PRESERVING_METHODS and isinstance(func, ast.Attribute):
        return _is_numeric_coercion(func.value)
    return False


def _df_column_targets(target: ast.AST) -> list[str]:
    """Column names written by df['c'] = …, df[['a', 'b']] = … or df.loc[:, 'c'] = …."""
    if not isinstance(target, ast.Subscript):
        return []
    base, key = target.value, target.slice
    if hasattr(ast, "Index") and isinstance(key, ast.Index):  # py<3.9 compat
        key = key.value
    if isinstance(base, ast.Attribute) and base.attr in {"loc", "iloc"}:
        base = base.value
        if isinstance(key, ast.Tuple) and len(key.elts) == 2:
            key = key.elts[1]
    if not (isinstance(base, ast.Name) and base.id == "df"):
        return []
    elts = key.elts if isinstance(key, (ast.List, ast.Tuple)) else [key]
    return [e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def _numerically_coerced_columns(tree: ast.AST) -> dict[str, int]:
    """Columns of ``df`` the code itself makes numeric, with the first line that does it.

    rc9: ``df['stroke'] = pd.to_numeric(df['stroke'], errors='coerce')`` followed
    by ``df[df['stroke'] == 1]`` was blocked twice because the schema said string,
    and the fallback then answered without the filter. Recognised:

        df['c'] = pd.to_numeric(...)            df['c'] = df['c'].astype(int)
        df[['a', 'c']] = df[['a', 'c']].apply(pd.to_numeric)
        df = df.assign(c=pd.to_numeric(...))    df = df.astype({'c': float})
    """
    coerced: dict[str, int] = {}

    def _mark(col: str, line: int) -> None:
        coerced[col] = min(line, coerced.get(col, line))

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            cols = _df_column_targets(target)
            if cols and _is_numeric_coercion(value):
                for col in cols:
                    _mark(col, node.lineno)
            if (
                isinstance(target, ast.Name) and target.id == "df"
                and isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            ):
                if value.func.attr == "assign":
                    for kw in value.keywords:
                        if kw.arg and _is_numeric_coercion(kw.value):
                            _mark(kw.arg, node.lineno)
                elif value.func.attr == "astype" and value.args and isinstance(value.args[0], ast.Dict):
                    for k, v in zip(value.args[0].keys, value.args[0].values):
                        if isinstance(k, ast.Constant) and isinstance(k.value, str) and _is_numeric_astype_arg(v):
                            _mark(k.value, node.lineno)
    return coerced


class ObjectColumnNumericComparisonVisitor(ast.NodeVisitor):
    """
    Flags comparisons like df['month'] == 6 when schema says the column is
    object/string. CSV reads can store numeric-looking values as strings, so
    raw numeric comparisons may silently return an empty dataset.

    A column the code has already made numeric (``df['c'] = pd.to_numeric(...)``
    and the like, on an earlier line) is no longer string-typed and is not
    flagged. Comparisons on a coerced local (``s = pd.to_numeric(df['c'])``;
    ``s == 1``) or inline (``pd.to_numeric(df['c']) == 1``) never match the
    df['c'] pattern in the first place.
    """
    def __init__(self, schema: dict[str, Any]):
        self.schema = schema or {}
        self.errors: list[str] = []
        self._coerced: dict[str, int] = {}

    def visit_Module(self, node: ast.Module):
        self._coerced = _numerically_coerced_columns(node)
        self.generic_visit(node)

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def visit_Compare(self, node: ast.Compare):
        operands = [node.left] + node.comparators
        for i in range(len(operands) - 1):
            op_left, op_right = operands[i], operands[i + 1]

            df_sub, const_val_node = None, None
            if (
                isinstance(op_left, ast.Subscript)
                and isinstance(op_left.value, ast.Name)
                and op_left.value.id == "df"
            ):
                df_sub, const_val_node = op_left, op_right
            elif (
                isinstance(op_right, ast.Subscript)
                and isinstance(op_right.value, ast.Name)
                and op_right.value.id == "df"
            ):
                df_sub, const_val_node = op_right, op_left

            if not df_sub or not isinstance(const_val_node, ast.Constant):
                continue

            col = self._extract_str_key(df_sub.slice)
            dtype = self.schema.get(col)
            if col in self._coerced and self._coerced[col] < node.lineno:
                continue
            if col and _is_string_like_dtype(dtype) and _is_numeric_literal(const_val_node.value):
                self.errors.append(
                    f"SemanticError on line {node.lineno}: "
                    f"Column '{col}' is typed as {dtype}, but it is being compared to numeric literal "
                    f"{const_val_node.value!r}. This can silently produce an empty filter when values are stored "
                    "as strings. Coerce the column for the comparison, for example: "
                    f"series = pd.to_numeric(df[{col!r}], errors='coerce'); df = df[series == {const_val_node.value!r}]"
                )

        self.generic_visit(node)


class StringEqualityWhitespaceFixer(ast.NodeTransformer):
    """
    Rewrites equality/inequality of a string-like column against a string literal
    so leading/trailing whitespace in the stored data does not silently produce
    an empty result:

        df['sex'] == 'Female'  ->  df['sex'].astype(str).str.strip() == 'Female'

    Only string/object/category columns are transformed (numeric columns are left
    unchanged). The strip affects ONLY the comparison; it does not mutate the
    dataframe or any values written out.
    """
    def __init__(self, schema):
        self.schema = schema or {}

    def _extract_str_key(self, slice_node):
        # Pull the column name string out of a df['col'] subscript slice.
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):  # py<3.9 compat
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def _df_col_name(self, node):
        # Return the column name iff node is exactly df['<str>'], else None.
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "df"
        ):
            return self._extract_str_key(node.slice)
        return None

    def _wrap_strip(self, subscript_node):
        # Build the AST for: <subscript>.astype(str).str.strip()
        astype_call = ast.Call(
            func=ast.Attribute(value=subscript_node, attr="astype", ctx=ast.Load()),
            args=[ast.Name(id="str", ctx=ast.Load())],
            keywords=[],
        )
        str_attr = ast.Attribute(value=astype_call, attr="str", ctx=ast.Load())
        return ast.Call(
            func=ast.Attribute(value=str_attr, attr="strip", ctx=ast.Load()),
            args=[],
            keywords=[],
        )

    @staticmethod
    def _is_str_const(n):
        return isinstance(n, ast.Constant) and isinstance(n.value, str)

    def visit_Compare(self, node: ast.Compare):
        self.generic_visit(node)

        # Only single == / != comparisons against a string literal.
        if len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            return node

        left, right = node.left, node.comparators[0]

        # Order A: df['col'] == 'literal'
        col = self._df_col_name(left)
        if col and self._is_str_const(right) and _is_string_like_dtype(self.schema.get(col)):
            node.left = self._wrap_strip(left)
            return node

        # Order B: 'literal' == df['col']
        col_r = self._df_col_name(right)
        if col_r and self._is_str_const(left) and _is_string_like_dtype(self.schema.get(col_r)):
            node.comparators[0] = self._wrap_strip(right)
            return node

        return node


class DeprecatedApiFixer(ast.NodeTransformer):
    """Rewrite removed APIs when there is a safe mechanical replacement."""

    REMOVED_NUMPY_ALIASES = {
        "bool": "bool",
        "float": "float",
        "int": "int",
        "object": "object",
        "str": "str",
    }

    RENAMED_METHODS = {
        "as_matrix": "to_numpy",
        "get_feature_names": "get_feature_names_out",
        "iteritems": "items",
    }

    #: Keywords only pandas' append ever took. Their presence identifies a
    #: DataFrame/Series append even when the result is discarded.
    PANDAS_APPEND_KWARGS = frozenset({"ignore_index", "verify_integrity", "sort"})

    @staticmethod
    def _looks_like_append(node) -> bool:
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and len(node.args) >= 1
        )

    @classmethod
    def _as_concat(cls, call: ast.Call) -> ast.Call:
        """`recv.append(other, ...)` -> `pd.concat([recv, other], ignore_index=True)`.

        A dict or a bare Series row is wrapped in a DataFrame first: concat takes
        frames, and `df.append({...}, ignore_index=True)` was the idiom pandas
        removed, so it is the shape most likely to turn up here.
        """
        receiver = call.func.value
        other = call.args[0]
        if isinstance(other, (ast.Dict, ast.DictComp)):
            other = ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="pd", ctx=ast.Load()),
                    attr="DataFrame", ctx=ast.Load(),
                ),
                args=[ast.List(elts=[other], ctx=ast.Load())],
                keywords=[],
            )
        ignore_index = next(
            (kw.value for kw in call.keywords if kw.arg == "ignore_index"),
            ast.Constant(value=True),
        )
        return ast.copy_location(
            ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id="pd", ctx=ast.Load()),
                    attr="concat", ctx=ast.Load(),
                ),
                args=[ast.List(elts=[receiver, other], ctx=ast.Load())],
                keywords=[ast.keyword(arg="ignore_index", value=ignore_index)],
            ),
            call,
        )

    def visit_Assign(self, node: ast.Assign):
        """`x = y.append(z)` is pandas: list.append returns None."""
        self.generic_visit(node)
        if self._looks_like_append(node.value):
            node.value = self._as_concat(node.value)
        return node

    @staticmethod
    def _is_one_hot_encoder_call(node: ast.Call) -> bool:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id == "OneHotEncoder"
        if isinstance(func, ast.Attribute):
            return func.attr == "OneHotEncoder"
        return False

    def visit_Attribute(self, node: ast.Attribute):
        self.generic_visit(node)
        if (
            isinstance(node.value, ast.Name)
            and node.value.id == "np"
            and node.attr in self.REMOVED_NUMPY_ALIASES
        ):
            return ast.copy_location(
                ast.Name(id=self.REMOVED_NUMPY_ALIASES[node.attr], ctx=node.ctx),
                node,
            )
        if node.attr in self.RENAMED_METHODS:
            node.attr = self.RENAMED_METHODS[node.attr]
        return node

    def visit_Call(self, node: ast.Call):
        self.generic_visit(node)
        # A pandas-only keyword identifies DataFrame.append even when the result
        # is thrown away. Checked before the OneHotEncoder early-return below.
        if self._looks_like_append(node) and any(
            kw.arg in self.PANDAS_APPEND_KWARGS for kw in node.keywords
        ):
            return self._as_concat(node)
        if not self._is_one_hot_encoder_call(node):
            return node

        has_sparse_output = any(keyword.arg == "sparse_output" for keyword in node.keywords)
        updated_keywords = []
        for keyword in node.keywords:
            if keyword.arg == "sparse":
                if not has_sparse_output:
                    keyword.arg = "sparse_output"
                    updated_keywords.append(keyword)
                continue
            updated_keywords.append(keyword)
        node.keywords = updated_keywords
        return node


class DeprecatedApiVisitor(ast.NodeVisitor):
    """Reject deprecated APIs whose replacement is too ambiguous to rewrite."""

    def __init__(self):
        self.errors: list[str] = []

    @staticmethod
    def _is_attr(node: ast.AST, base: str, attr: str) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == base
            and node.attr == attr
        )

    def visit_ImportFrom(self, node: ast.ImportFrom):
        module = node.module or ""
        if module == "sklearn.cross_validation" or module.startswith("sklearn.cross_validation."):
            self.errors.append(
                f"SemanticError on line {node.lineno}: sklearn.cross_validation is removed. "
                "Use sklearn.model_selection instead."
            )
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        if node.attr == "ix":
            self.errors.append(
                f"SemanticError on line {node.lineno}: pandas .ix[] is removed. "
                "Use .loc[] for label-based selection or .iloc[] for positional selection."
            )
        if self._is_attr(node, "pd", "np"):
            self.errors.append(
                f"SemanticError on line {node.lineno}: pd.np is removed. Import numpy as np directly."
            )
        if self._is_attr(node, "pd", "Panel"):
            self.errors.append(
                f"SemanticError on line {node.lineno}: pd.Panel is removed. Use a DataFrame, xarray, or another explicit structure."
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "df"
        ):
            self.errors.append(
                f"SemanticError on line {node.lineno}: df.append() is removed in modern pandas. "
                "Use pd.concat([...], ignore_index=True) instead."
            )
        self.generic_visit(node)


class NumericStringComparisonFixer(ast.NodeTransformer):
    def __init__(self, schema):
        self.schema = schema or {}

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value

        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value

        return None

    def visit_Compare(self, node):
        self.generic_visit(node)

        operands = [node.left] + node.comparators

        for i in range(len(operands) - 1):
            left = operands[i]
            right = operands[i + 1]

            df_sub = None
            const = None

            if (
                isinstance(left, ast.Subscript)
                and isinstance(left.value, ast.Name)
                and left.value.id == "df"
            ):
                df_sub = left
                const = right

            elif (
                isinstance(right, ast.Subscript)
                and isinstance(right.value, ast.Name)
                and right.value.id == "df"
            ):
                df_sub = right
                const = left

            if not df_sub:
                continue

            col = self._extract_str_key(df_sub.slice)

            if (
                col
                and _is_numeric_dtype(self.schema.get(col))
                and isinstance(const, ast.Constant)
                and isinstance(const.value, str)
            ):
                val = const.value

                if val.replace(".", "", 1).isdigit():
                    const.value = (
                        float(val) if "." in val else int(val)
                    )

        return node


class InvalidPivotAggVisitor(ast.NodeVisitor):
    """AST visitor to prevent aggregating non-numeric columns in pivot_table using numeric aggregation functions."""
    def __init__(self, schema: dict[str, Any]):
        self.schema = schema or {}
        self.errors: list[str] = []

    def visit_Call(self, node: ast.Call):
        is_pivot = False
        if isinstance(node.func, ast.Attribute) and node.func.attr == 'pivot_table':
            is_pivot = True
            
        if is_pivot:
            def _extract_val(v_node):
                if isinstance(v_node, ast.Constant):
                    return v_node.value
                elif isinstance(v_node, ast.List):
                    return [_extract_val(el) for el in v_node.elts]
                elif isinstance(v_node, ast.Name):
                    return v_node.id
                elif isinstance(v_node, ast.Attribute):
                    base = _extract_val(v_node.value)
                    if base:
                        return f"{base}.{v_node.attr}"
                    return v_node.attr
                return None

            kwargs = {}
            for kw in node.keywords:
                if kw.arg:
                    extracted = _extract_val(kw.value)
                    if extracted is not None:
                        kwargs[kw.arg] = extracted
            
            aggfunc = kwargs.get('aggfunc', 'mean')
            aggfunc_str = str(aggfunc).lower()
            
            numeric_aggs = ['sum', 'mean', 'median', 'std', 'var']
            is_numeric_agg = any(na in aggfunc_str for na in numeric_aggs)
                    
            if is_numeric_agg:
                values = kwargs.get('values')
                if not values:
                    # try to extract from positional arguments
                    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == 'pd':
                        if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                            values = node.args[1].value
                    else:
                        if len(node.args) > 0 and isinstance(node.args[0], ast.Constant):
                            values = node.args[0].value
                            
                if values:
                    vals = values if isinstance(values, list) else [values]
                    for val in vals:
                        dtype = self.schema.get(val)
                        if dtype and not _is_numeric_dtype(dtype):
                            self.errors.append(
                                f"SemanticError on line {node.lineno}: Cannot aggregate non-numeric column '{val}' (dtype: {dtype}) using aggfunc '{aggfunc}' in pivot_table. Use a valid numeric column or a different aggregation function."
                            )

        self.generic_visit(node)

class InvalidRegexVisitor(ast.NodeVisitor):
    """AST visitor to prevent invalid regular expressions in pandas str accessors and re module."""
    def __init__(self):
        self.errors: list[str] = []
        self.string_vars: dict[str, str] = {}

    def visit_Assign(self, node: ast.Assign):
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.string_vars[target.id] = node.value.value
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        is_regex_call = False
        func_name = ""
        
        skip_check = any(kw.arg == 'regex' and isinstance(kw.value, ast.Constant) and kw.value.value is False for kw in node.keywords)
        has_regex_true = any(kw.arg == 'regex' and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in node.keywords)

        if not skip_check and isinstance(node.func, ast.Attribute):
            if node.func.attr in ('extract', 'extractall', 'contains', 'match', 'findall', 'replace'):
                if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == 'str':
                    is_regex_call = True
                    func_name = f".str.{node.func.attr}"
                elif node.func.attr == 'replace' and has_regex_true:
                    is_regex_call = True
                    func_name = ".replace"
            elif isinstance(node.func.value, ast.Name) and node.func.value.id == 're':
                if node.func.attr in ('compile', 'match', 'search', 'findall', 'sub', 'split'):
                    is_regex_call = True
                    func_name = f"re.{node.func.attr}"
        
        if is_regex_call:
            pattern = None
            for kw in node.keywords:
                if kw.arg in ('pat', 'pattern', 'to_replace'):
                    if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        pattern = kw.value.value
                    elif isinstance(kw.value, ast.Name) and kw.value.id in self.string_vars:
                        pattern = self.string_vars[kw.value.id]
                    
            if pattern is None and len(node.args) > 0:
                first_arg = node.args[0]
                if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                    pattern = first_arg.value
                elif isinstance(first_arg, ast.Name) and first_arg.id in self.string_vars:
                    pattern = self.string_vars[first_arg.id]
                    
            if pattern is not None:
                try:
                    import re
                    re.compile(pattern)
                except re.error as e:
                    self.errors.append(
                        f"SemanticError on line {node.lineno}: Invalid regular expression '{pattern}' in {func_name}(): {e}"
                    )
        
        self.generic_visit(node)


def _prompt_requests_missing_value_removal(prompt: str) -> bool:
    lowered = (prompt or "").lower()
    return bool(
        re.search(
            r"\b(drop|remove|filter\s+out|exclude|delete)\b.*\b("
            r"na|nan|null|missing|blank|empty\s+values?)\b",
            lowered,
        )
        or re.search(
            r"\b(non[-\s]?null|not\s+null|not\s+missing|without\s+missing|complete\s+cases?)\b",
            lowered,
        )
    )


class BlanketDropnaVisitor(ast.NodeVisitor):
    """Detect broad row deletion from df.dropna() when missing-value removal was not requested."""

    def __init__(self, user_prompt: str):
        self.errors: list[str] = []
        self.missing_removal_requested = _prompt_requests_missing_value_removal(user_prompt)

    def visit_Call(self, node: ast.Call):
        if (
            not self.missing_removal_requested
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "dropna"
        ):
            is_direct_df_dropna = (
                isinstance(node.func.value, ast.Name)
                and node.func.value.id == "df"
            )
            if not is_direct_df_dropna:
                self.generic_visit(node)
                return

            has_subset = any(keyword.arg == "subset" for keyword in node.keywords)
            if not has_subset:
                self.errors.append(
                    f"SemanticError on line {node.lineno}: Blanket dropna() removes valid rows with sparse optional fields. "
                    "Do not drop missing values unless the user explicitly asks for it; apply the requested filter directly."
                )
        self.generic_visit(node)


class UnsafeNullableStringApplyVisitor(ast.NodeVisitor):
    """Detect nullable df['col'].apply(lambda x: string ops on x) without a null/type guard."""

    STRING_METHODS = {
        "capitalize",
        "casefold",
        "count",
        "endswith",
        "find",
        "index",
        "isalnum",
        "isalpha",
        "isdigit",
        "islower",
        "isnumeric",
        "isspace",
        "istitle",
        "isupper",
        "lower",
        "lstrip",
        "partition",
        "replace",
        "rfind",
        "rpartition",
        "rsplit",
        "rstrip",
        "split",
        "startswith",
        "strip",
        "title",
        "upper",
    }

    def __init__(self, schema: dict[str, Any]):
        self.schema = schema or {}
        self.errors: list[str] = []

    def _extract_str_key(self, slice_node):
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            return slice_node.value
        if hasattr(ast, "Index") and isinstance(slice_node, ast.Index):
            val = slice_node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value
        return None

    def _extract_direct_df_column(self, node: ast.AST) -> str | None:
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "df"
        ):
            return self._extract_str_key(node.slice)
        return None

    def _references_lambda_arg(self, node: ast.AST, arg_names: set[str]) -> bool:
        return any(isinstance(child, ast.Name) and child.id in arg_names for child in ast.walk(node))

    def _is_isinstance_str_guard(self, node: ast.Call, arg_names: set[str]) -> bool:
        if not (isinstance(node.func, ast.Name) and node.func.id == "isinstance"):
            return False
        if len(node.args) < 2 or not self._references_lambda_arg(node.args[0], arg_names):
            return False

        type_arg = node.args[1]
        if isinstance(type_arg, ast.Name) and type_arg.id == "str":
            return True
        if isinstance(type_arg, ast.Tuple):
            return any(isinstance(elt, ast.Name) and elt.id == "str" for elt in type_arg.elts)
        return False

    def _is_pd_null_check(self, node: ast.Call, arg_names: set[str], safe_when_true: bool) -> bool:
        safe_names = {"notna", "notnull"} if safe_when_true else {"isna", "isnull"}
        func = node.func
        if isinstance(func, ast.Attribute):
            func_name = func.attr
        elif isinstance(func, ast.Name):
            func_name = func.id
        else:
            return False

        return func_name in safe_names and any(
            self._references_lambda_arg(arg, arg_names) for arg in node.args
        )

    def _has_null_or_type_guard(self, node: ast.AST, arg_names: set[str]) -> bool:
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                if self._is_isinstance_str_guard(child, arg_names):
                    return True
                if self._is_pd_null_check(child, arg_names, safe_when_true=True):
                    return True
            elif (
                isinstance(child, ast.UnaryOp)
                and isinstance(child.op, ast.Not)
                and isinstance(child.operand, ast.Call)
                and self._is_pd_null_check(child.operand, arg_names, safe_when_true=False)
            ):
                return True
        return False

    def _uses_string_membership_or_method(self, node: ast.AST, arg_names: set[str]) -> bool:
        for child in ast.walk(node):
            if isinstance(child, ast.Compare) and any(
                isinstance(op, (ast.In, ast.NotIn)) for op in child.ops
            ):
                operands = [child.left] + list(child.comparators)
                if any(self._references_lambda_arg(operand, arg_names) for operand in operands):
                    return True
            elif (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in self.STRING_METHODS
                and self._references_lambda_arg(child.func.value, arg_names)
            ):
                return True
        return False

    def visit_Call(self, node: ast.Call):
        if not (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "apply"
            and node.args
            and isinstance(node.args[0], ast.Lambda)
        ):
            self.generic_visit(node)
            return

        col = self._extract_direct_df_column(node.func.value)
        lambda_node = node.args[0]
        arg_names = {arg.arg for arg in lambda_node.args.args}
        dtype = self.schema.get(col)

        if (
            col
            and arg_names
            and self._uses_string_membership_or_method(lambda_node.body, arg_names)
            and not self._has_null_or_type_guard(lambda_node.body, arg_names)
        ):
            dtype_text = f" ({dtype})" if dtype else ""
            self.errors.append(
                f"SemanticError on line {node.lineno}: Column '{col}'{dtype_text} may contain null/NaN values, "
                "but this lambda uses string parsing before null/type handling. Build a clean Series for only this "
                f"column, for example df[{col!r}].dropna().astype(str), or guard the lambda with pd.notna(x) "
                "or isinstance(x, str). Do not drop the whole dataframe for this."
            )

        self.generic_visit(node)


def _requires_sparse_similarity(prompt: str) -> bool:
    prompt_lower = (prompt or "").lower()
    if not ("cosine similarity" in prompt_lower or "similarity matrix" in prompt_lower):
        return False

    bounded_small_terms = [
        "small subset",
        "sample of",
        "top 10",
        "top 20",
        "top 50",
        "first 10",
        "first 20",
        "first 50",
        "10 products",
        "20 products",
        "50 products",
        "10 users",
        "20 users",
        "50 users",
        "numeric columns",
    ]
    unbounded_large_terms = [
        "full",
        "all unique",
        "entire",
        "large",
        "high-cardinality",
        "high cardinality",
        "co-occurrence",
        "cooccurrence",
        "recommender",
        "user-item",
        "rating matrix",
        "product-order",
        "product-product",
    ]

    if any(term in prompt_lower for term in bounded_small_terms) and not any(
        term in prompt_lower for term in unbounded_large_terms
    ):
        return False

    return any(
        term in prompt_lower
        for term in [
            "pairwise",
            "co-occurrence",
            "cooccurrence",
            "product",
            "user-item",
            "rating matrix",
            "recommender",
        ]
    )


class DenseSimilarityMatrixVisitor(ast.NodeVisitor):
    """Blocks dense matrix construction for high-cardinality cosine/co-occurrence prompts."""
    def __init__(self):
        self.errors: list[str] = []
        self.saw_cosine_similarity = False
        self.saw_sparse_constructor = False
        self.saw_dense_matrix_builder = False
        self.saw_dense_conversion = False
        self.cosine_dense_output_false = False
        self.factorize_code_vars: set[str] = set()
        self.saw_factorize_nunique_error = False
        self.raw_coordinate_list_vars: set[str] = set()
        self.saw_similarity_coo_coordinates = False
        self.saw_unique_pair_filter = False
        self.coo_row_vars: set[str] = set()
        self.coo_col_vars: set[str] = set()
        self.product_label_vars: set[str] = set()
        self.cosine_called_on_untransposed_incidence = False
        self.saw_product_label_mapping = False

    def _call_name(self, node: ast.Call) -> str:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            parts = [func.attr]
            value = func.value
            while isinstance(value, ast.Attribute):
                parts.append(value.attr)
                value = value.value
            if isinstance(value, ast.Name):
                parts.append(value.id)
            return ".".join(reversed(parts))
        return ""

    def _is_dataframe_column_access(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id in {"df", "data", "dataset"}
        )

    def _is_raw_dataframe_column_coordinate(self, node: ast.AST) -> bool:
        """Detects raw df['id'].values-style sparse coordinates that can exceed matrix shape."""
        if self._is_dataframe_column_access(node):
            return True

        if isinstance(node, ast.Name) and node.id in self.raw_coordinate_list_vars:
            return True

        if isinstance(node, ast.Attribute):
            if node.attr in {"values", "array"}:
                return self._is_raw_dataframe_column_coordinate(node.value)
            return False

        if isinstance(node, ast.Call):
            name = self._call_name(node)
            if name.lower().endswith((".to_numpy", ".tolist")) and isinstance(node.func, ast.Attribute):
                return self._is_raw_dataframe_column_coordinate(node.func.value)
            return False

        return False

    def _groupby_key_var(self, node: ast.For) -> str | None:
        if not isinstance(node.target, ast.Tuple) or not node.target.elts:
            return None
        if not isinstance(node.target.elts[0], ast.Name):
            return None
        if not isinstance(node.iter, ast.Call):
            return None

        iter_name = self._call_name(node.iter).lower()
        if not iter_name.endswith(".groupby"):
            return None
        return node.target.elts[0].id

    def _list_append_name(self, node: ast.Call) -> str | None:
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and isinstance(node.func.value, ast.Name)
        ):
            return node.func.value.id
        return None

    def _find_raw_group_key_appends(self, statements: list[ast.stmt], key_var: str) -> set[str]:
        raw_lists: set[str] = set()
        for child in ast.walk(ast.Module(body=statements, type_ignores=[])):
            if not isinstance(child, ast.Call) or not child.args:
                continue
            list_name = self._list_append_name(child)
            if list_name and isinstance(child.args[0], ast.Name) and child.args[0].id == key_var:
                raw_lists.add(list_name)
        return raw_lists

    def _sparse_constructor_uses_raw_coordinates(self, node: ast.Call) -> bool:
        if not node.args:
            return False

        data_arg = node.args[0]
        if not isinstance(data_arg, ast.Tuple) or len(data_arg.elts) < 2:
            return False

        coords_arg = data_arg.elts[1]
        if not isinstance(coords_arg, ast.Tuple) or len(coords_arg.elts) < 2:
            return False

        return any(self._is_raw_dataframe_column_coordinate(coord) for coord in coords_arg.elts[:2])

    def _is_coo_coordinate_attr(self, node: ast.AST, attr: str | None = None) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr in {"row", "col"}
            and (attr is None or node.attr == attr)
        )

    def _is_row_expr(self, node: ast.AST) -> bool:
        return (
            self._is_coo_coordinate_attr(node, "row")
            or (isinstance(node, ast.Name) and node.id in self.coo_row_vars)
            or self._is_named_product_pair_column(node, "a")
        )

    def _is_col_expr(self, node: ast.AST) -> bool:
        return (
            self._is_coo_coordinate_attr(node, "col")
            or (isinstance(node, ast.Name) and node.id in self.coo_col_vars)
            or self._is_named_product_pair_column(node, "b")
        )

    def _is_named_product_pair_column(self, node: ast.AST, side: str) -> bool:
        if isinstance(node, ast.Name):
            return node.id.lower() in {f"product_id_{side}", f"item_id_{side}", f"{side}_id"}

        if not isinstance(node, ast.Subscript):
            return False

        slice_node = node.slice
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            column_name = slice_node.value.lower()
            return column_name in {
                f"product_id_{side}",
                f"item_id_{side}",
                f"{side}_id",
            }
        return False

    def _is_incidence_matrix_name(self, node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Name)
            and any(term in node.id.lower() for term in ["incidence", "matrix", "sparse_matrix"])
        )

    def _is_product_label_mapping(self, node: ast.AST) -> bool:
        return isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in self.product_label_vars

    def _comparison_is_unique_pair_filter(self, node: ast.Compare) -> bool:
        if len(node.ops) != 1 or len(node.comparators) != 1:
            return False

        left = node.left
        right = node.comparators[0]
        op = node.ops[0]
        compares_row_col = (self._is_row_expr(left) and self._is_col_expr(right)) or (
            self._is_col_expr(left) and self._is_row_expr(right)
        )
        if not compares_row_col:
            return False

        return isinstance(op, (ast.Lt, ast.Gt, ast.NotEq))

    def visit_Assign(self, node: ast.Assign):
        if isinstance(node.value, ast.Call) and self._call_name(node.value).lower().endswith("factorize"):
            for target in node.targets:
                if isinstance(target, ast.Tuple) and target.elts and isinstance(target.elts[0], ast.Name):
                    self.factorize_code_vars.add(target.elts[0].id)
                    if len(target.elts) > 1 and isinstance(target.elts[1], ast.Name):
                        label_var = target.elts[1].id
                        if "product" in label_var.lower() or "item" in label_var.lower():
                            self.product_label_vars.add(label_var)

        if isinstance(node.value, ast.Call) and self._call_name(node.value).lower().endswith("unique"):
            for target in node.targets:
                if isinstance(target, ast.Name) and ("product" in target.id.lower() or "item" in target.id.lower()):
                    self.product_label_vars.add(target.id)

        if self._is_coo_coordinate_attr(node.value):
            self.saw_similarity_coo_coordinates = True
            for target in node.targets:
                if isinstance(target, ast.Name):
                    if node.value.attr == "row":
                        self.coo_row_vars.add(target.id)
                    elif node.value.attr == "col":
                        self.coo_col_vars.add(target.id)

        self.generic_visit(node)

    def visit_For(self, node: ast.For):
        key_var = self._groupby_key_var(node)
        if key_var:
            self.raw_coordinate_list_vars.update(self._find_raw_group_key_appends(node.body, key_var))

        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        name = self._call_name(node)
        name_lower = name.lower()

        if (
            name_lower.endswith(".nunique")
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in self.factorize_code_vars
            and not self.saw_factorize_nunique_error
        ):
            self.saw_factorize_nunique_error = True
            self.errors.append(
                "SemanticError: pd.factorize returns NumPy code arrays, so .nunique() is invalid on factorized codes. "
                "Use len(unique_labels) from the second pd.factorize return value for sparse matrix shape."
            )

        if name_lower.endswith("cosine_similarity"):
            self.saw_cosine_similarity = True
            if node.args and self._is_incidence_matrix_name(node.args[0]):
                self.cosine_called_on_untransposed_incidence = True
            for kw in node.keywords:
                if (
                    kw.arg == "dense_output"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is False
                ):
                    self.cosine_dense_output_false = True

        if name_lower in {
            "pd.pivot_table",
            "pandas.pivot_table",
            "pd.crosstab",
            "pandas.crosstab",
            "pd.get_dummies",
            "pandas.get_dummies",
        } or name_lower.endswith((".pivot_table", ".crosstab", ".get_dummies")):
            self.saw_dense_matrix_builder = True

        if name_lower.endswith((".toarray", ".todense")):
            self.saw_dense_conversion = True

        if name_lower.endswith((
            "csr_matrix",
            "coo_matrix",
            "csc_matrix",
            "lil_matrix",
            "dok_matrix",
        )):
            self.saw_sparse_constructor = True
            if self._sparse_constructor_uses_raw_coordinates(node):
                self.errors.append(
                    "SemanticError: Sparse matrix coordinates must use compact zero-based integer codes. "
                    "Do not pass raw dataframe IDs like df['order_id'].values or df['product_id'].values "
                    "directly into coo_matrix/csr_matrix; factorize or map both dimensions first."
                )

        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        if node.attr in {"row", "col"}:
            self.saw_similarity_coo_coordinates = True

        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        if self._is_product_label_mapping(node):
            self.saw_product_label_mapping = True

        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare):
        if self._comparison_is_unique_pair_filter(node):
            self.saw_unique_pair_filter = True

        self.generic_visit(node)

    def finalize(self):
        if self.saw_dense_matrix_builder:
            self.errors.append(
                "SemanticError: This pairwise cosine/co-occurrence request must use sparse matrices. "
                "Do not build dense matrices with pivot_table, crosstab, or get_dummies. "
                "Build a scipy.sparse COO/CSR incidence matrix instead."
            )
        if self.saw_dense_conversion:
            self.errors.append(
                "SemanticError: This pairwise cosine/co-occurrence request must stay sparse. "
                "Do not call .toarray() or .todense()."
            )
        if self.saw_cosine_similarity and not self.cosine_dense_output_false:
            self.errors.append(
                "SemanticError: cosine_similarity must be called with dense_output=False for sparse pairwise similarity requests."
            )
        if self.saw_cosine_similarity and not self.saw_sparse_constructor:
            self.errors.append(
                "SemanticError: Build the product/order incidence matrix with scipy.sparse.coo_matrix or csr_matrix before cosine_similarity."
            )
        if self.saw_cosine_similarity and self.saw_similarity_coo_coordinates and not self.saw_unique_pair_filter:
            self.errors.append(
                "SemanticError: Symmetric pairwise similarity output must remove self-pairs and duplicate mirrored pairs. "
                "Filter COO coordinates with row < col, or an equivalent product_id_a/product_id_b comparison, before returning the edge-list."
            )
        if self.cosine_called_on_untransposed_incidence and self.saw_product_label_mapping:
            self.errors.append(
                "SemanticError: Product-product similarity from an order-by-product incidence matrix must compute "
                "cosine_similarity(incidence_matrix.T, dense_output=False). Calling cosine_similarity on the untransposed "
                "incidence matrix computes order-order similarity, so its row/column indexes cannot be mapped to product IDs."
            )
class GroupbyCumsumResetIndexVisitor(ast.NodeVisitor):
    """Reject groupby-selected cumsum reset_index chains that drop grouping columns."""
    def __init__(self):
        self.errors: list[str] = []

    def _extract_constant(self, node):
        if isinstance(node, ast.Constant):
            return node.value
        return None

    def _extract_groupby_columns(self, node: ast.Call) -> list[str]:
        if not (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "groupby"
        ):
            return []

        if not node.args:
            return []

        first_arg = node.args[0]
        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
            return [first_arg.value]
        if isinstance(first_arg, ast.List):
            return [
                elt.value
                for elt in first_arg.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
        return []

    def _find_groupby_cumsum_chain(self, node: ast.AST) -> tuple[list[str], str | None] | None:
        # Match: df.groupby(group_col)[value_col].cumsum()
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "cumsum"
            and isinstance(node.func.value, ast.Subscript)
        ):
            return None

        selected = node.func.value
        value_col = self._extract_constant(selected.slice)
        groupby_call = selected.value

        if not isinstance(groupby_call, ast.Call):
            return None

        group_cols = self._extract_groupby_columns(groupby_call)
        if not group_cols:
            return None

        return group_cols, value_col if isinstance(value_col, str) else None

    def visit_Call(self, node: ast.Call):
        # Match: df.groupby(group_col)[value_col].cumsum().reset_index()
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "reset_index"
        ):
            chain = self._find_groupby_cumsum_chain(node.func.value)
            if chain:
                group_cols, value_col = chain
                group_desc = ", ".join(repr(col) for col in group_cols)
                value_desc = repr(value_col) if value_col else "the value column"
                self.errors.append(
                    "SemanticError on line "
                    f"{node.lineno}: Do not use groupby({group_desc})[{value_desc}].cumsum().reset_index(). "
                    "That returns index/value columns and drops the grouping column. "
                    "First aggregate into a DataFrame, then add the cumulative column, e.g. "
                    f"result = df.groupby({group_desc}, as_index=False)[{value_desc}].sum(); "
                    f"result['cumulative_{value_col or 'value'}'] = result[{value_desc}].cumsum(); "
                    "return result."
                )

        self.generic_visit(node)


class LargeGridSearchVisitor(ast.NodeVisitor):
    """Blocks exhaustive GridSearchCV calls that are too large for local execution."""
    MAX_TOTAL_FITS = 100

    def __init__(self):
        self.assigned_grids: dict[str, int] = {}
        self.errors: list[str] = []

    def _range_len(self, node: ast.Call) -> int | None:
        if not isinstance(node.func, ast.Name) or node.func.id != "range":
            return None

        args: list[int] = []
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, int):
                args.append(arg.value)
            else:
                return None

        try:
            return len(range(*args))
        except TypeError:
            return None

    def _value_options_count(self, node: ast.AST) -> int | None:
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return len(node.elts)
        if isinstance(node, ast.Call):
            return self._range_len(node)
        if isinstance(node, ast.Constant):
            return 1
        return None

    def _grid_size(self, node: ast.AST) -> int | None:
        if isinstance(node, ast.Dict):
            total = 1
            for value in node.values:
                count = self._value_options_count(value)
                if count is None:
                    return None
                total *= max(count, 1)
                if total > self.MAX_TOTAL_FITS:
                    return total
            return total

        if isinstance(node, (ast.List, ast.Tuple)):
            total = 0
            for elt in node.elts:
                size = self._grid_size(elt)
                if size is None:
                    return None
                total += size
                if total > self.MAX_TOTAL_FITS:
                    return total
            return total

        return None

    def _is_grid_search_call(self, node: ast.Call) -> bool:
        if isinstance(node.func, ast.Name):
            return node.func.id == "GridSearchCV"
        if isinstance(node.func, ast.Attribute):
            return node.func.attr == "GridSearchCV"
        return False

    def _extract_grid_size_from_call(self, node: ast.Call) -> int | None:
        param_grid_node = None
        if len(node.args) >= 2:
            param_grid_node = node.args[1]

        for kw in node.keywords:
            if kw.arg == "param_grid":
                param_grid_node = kw.value
                break

        if param_grid_node is None:
            return None

        if isinstance(param_grid_node, ast.Name):
            return self.assigned_grids.get(param_grid_node.id)

        return self._grid_size(param_grid_node)

    def _extract_cv(self, node: ast.Call) -> int:
        for kw in node.keywords:
            if (
                kw.arg == "cv"
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, int)
            ):
                return max(kw.value.value, 1)
        return 5

    def visit_Assign(self, node: ast.Assign):
        grid_size = self._grid_size(node.value)
        if grid_size is not None:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.assigned_grids[target.id] = grid_size

        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        if self._is_grid_search_call(node):
            grid_size = self._extract_grid_size_from_call(node)
            cv = self._extract_cv(node)

            if grid_size is not None:
                total_fits = grid_size * cv
                if total_fits > self.MAX_TOTAL_FITS:
                    self.errors.append(
                        f"SemanticError on line {node.lineno}: GridSearchCV would run "
                        f"{total_fits} fits ({grid_size} parameter combinations * cv={cv}), "
                        f"which is too large for local execution. Use a smaller grid, "
                        f"RandomizedSearchCV with n_iter <= 20, cv <= 3, or skip exhaustive search."
                    )

        self.generic_visit(node)

def _subscript_key(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if hasattr(ast, "Index") and isinstance(node, ast.Index):
        return _subscript_key(node.value)
    return None


def _call_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        parts = [node.func.attr]
        value = node.func.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name):
            parts.append(value.id)
        return ".".join(reversed(parts))
    return ""


def _extract_column_reference(node: ast.AST) -> str | None:
    if isinstance(node, ast.Subscript):
        key = _subscript_key(node.slice)
        if key:
            base = node.value
            if isinstance(base, ast.Name):
                return f"{base.id}[{key}]"
            if isinstance(base, ast.Subscript):
                nested = _extract_column_reference(base)
                if nested:
                    return f"{nested}[{key}]"
    if isinstance(node, ast.Name):
        return node.id
    return None


class LabelEncoderMisuseVisitor(ast.NodeVisitor):
    """Flags one LabelEncoder being fitted to multiple distinct fields."""
    def __init__(self):
        self.encoder_vars: set[str] = set()
        self.fit_sources: dict[str, set[str]] = {}
        self.errors: list[str] = []

    def visit_Assign(self, node: ast.Assign):
        if isinstance(node.value, ast.Call) and _call_name(node.value).endswith("LabelEncoder"):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.encoder_vars.add(target.id)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in {"fit", "fit_transform"}
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in self.encoder_vars
            and node.args
        ):
            encoder_name = node.func.value.id
            source = _extract_column_reference(node.args[0]) or ast.unparse(node.args[0])
            sources = self.fit_sources.setdefault(encoder_name, set())
            sources.add(source)
            if len(sources) > 1:
                self.errors.append(
                    f"SemanticError on line {node.lineno}: LabelEncoder '{encoder_name}' is fitted to multiple fields "
                    f"({', '.join(sorted(sources))}). Use one encoder per categorical feature and a separate target encoder."
                )
        self.generic_visit(node)


class SyntheticPredictionDataVisitor(ast.NodeVisitor):
    """
    Blocks fabricated DataFrames being passed into model prediction or encoder transforms.
    Evaluation should use X_test/existing rows unless user-provided new data exists.
    """
    def __init__(self):
        self.synthetic_dataframe_vars: set[str] = set()
        self.errors: list[str] = []

    def visit_Assign(self, node: ast.Assign):
        if isinstance(node.value, ast.Call) and _call_name(node.value) == "pd.DataFrame":
            has_literal_payload = bool(node.value.args) or any(
                kw.arg in {"data", None} for kw in node.value.keywords
            )
            if has_literal_payload:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id != "df":
                        self.synthetic_dataframe_vars.add(target.id)
        self.generic_visit(node)

    def _uses_synthetic_dataframe(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name) and node.id in self.synthetic_dataframe_vars:
            return node.id
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            if node.value.id in self.synthetic_dataframe_vars:
                return node.value.id
        return None

    def visit_Call(self, node: ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"predict", "predict_proba", "transform"}:
            for arg in node.args:
                synthetic_var = self._uses_synthetic_dataframe(arg)
                if synthetic_var:
                    self.errors.append(
                        f"SemanticError on line {node.lineno}: Do not pass fabricated DataFrame '{synthetic_var}' "
                        "to model prediction or encoder transformation. Use X_test/existing rows, or only user-provided new rows."
                    )
        self.generic_visit(node)


class FilteredMLTrainingVisitor(ast.NodeVisitor):
    """Detects ML training on a row-filtered dataset."""
    def __init__(self):
        self.has_row_filter = False
        self.has_model_fit = False

    def _is_row_filter(self, value: ast.AST) -> bool:
        if not isinstance(value, ast.Subscript):
            return False
        slice_node = value.slice
        return isinstance(slice_node, (ast.Compare, ast.BoolOp, ast.UnaryOp, ast.Call, ast.BinOp))

    def visit_Assign(self, node: ast.Assign):
        if self._is_row_filter(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {"df", "X", "y"}:
                    self.has_row_filter = True
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "fit":
            self.has_model_fit = True
        self.generic_visit(node)


class DatabaseWriteVisitor(ast.NodeVisitor):
    """HARD: analysis code never connects to or writes into a database.

    rc10 (D1 e_expiry): after a cancelled transfer and a bare "yes", the analysis
    coder planned ``df.to_sql(name=..., con=tgt_conn, if_exists='append')`` into
    the warehouse, with no confirmation shown. The sandbox has the drivers; only
    the model's own choice to raise kept the rows out. A database write belongs
    to the transfer path, which confirms first, so here the analysis code may not
    import a driver, open an engine or connection, or run write SQL. Its data
    arrives as a file (input.csv); it has no database to read either.

    The transfer agent's own generated code is validated by the same node and
    is exempt only when its pipeline says so (``dta_transfer_codegen``).
    """

    RULE = "NoDatabaseWrites"
    # Root modules of database drivers and ORMs; google.cloud.bigquery and
    # snowflake.connector are matched on their full dotted prefix.
    _DRIVER_MODULES = {
        "sqlalchemy", "psycopg", "psycopg2", "psycopg2cffi", "pymysql", "MySQLdb", "mysql",
        "pymongo", "motor", "asyncpg", "aiomysql", "aiopg", "aiosqlite", "pyodbc", "pymssql",
        "cx_Oracle", "oracledb", "redshift_connector", "teradatasql", "ibm_db", "trino",
        "clickhouse_driver", "clickhouse_connect", "databricks", "sqlmodel", "peewee",
        "pandas_gbq",
    }
    _DRIVER_PREFIXES = ("snowflake.connector", "google.cloud.bigquery", "google.cloud.spanner")
    _ENGINE_CALLS = {"create_engine", "create_async_engine", "engine_from_config"}
    _FRAME_WRITERS = {"to_sql", "to_gbq"}
    _DB_READERS = {"read_sql", "read_sql_query", "read_sql_table", "read_gbq"}
    _MONGO_WRITES = {
        "insert_one", "insert_many", "update_one", "update_many", "replace_one",
        "delete_one", "delete_many", "bulk_write", "drop_collection", "drop_database",
        "find_one_and_update", "find_one_and_replace", "find_one_and_delete",
    }
    _SQL_RUNNERS = {"execute", "executemany", "executescript", "exec_driver_sql", "text", "sql"}
    # A statement that writes: its leading keyword, or a write clause anywhere
    # (a CTE can front an INSERT). REPLACE(...) inside a SELECT is a function,
    # not a statement, so keywords are only read at a statement's start.
    _WRITE_SQL_LEAD_RE = re.compile(
        r"^\s*(?:(?:--[^\n]*\n|/\*[^*]*(?:\*(?!/)[^*]*)*\*/)\s*)*(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|TRUNCATE|"
        r"REPLACE|MERGE|UPSERT|GRANT|REVOKE|ATTACH|COPY|VACUUM)\b",
        re.IGNORECASE | re.DOTALL,
    )
    _WRITE_SQL_ANY_RE = re.compile(
        r"\b(INSERT\s+INTO|DELETE\s+FROM|UPDATE\s+[\w.\"`\[\]]+\s+SET)\b", re.IGNORECASE)
    # Spark/DuckDB temporary views live in the session, not in a database.
    _TEMP_VIEW_RE = re.compile(
        r"^\s*CREATE\s+(?:OR\s+REPLACE\s+)?(?:GLOBAL\s+)?TEMP(?:ORARY)?\s+VIEW\b", re.IGNORECASE)

    @classmethod
    def _sql_write_verb(cls, sql: str) -> str | None:
        for statement in sql.split(";"):
            if cls._TEMP_VIEW_RE.match(statement):
                continue
            m = cls._WRITE_SQL_LEAD_RE.match(statement) or cls._WRITE_SQL_ANY_RE.search(statement)
            if m:
                return m.group(1).split()[0].upper()
        return None

    def __init__(self):
        self.errors: list[str] = []
        self._string_names: dict[str, str] = {}
        # "import sqlite3 as db" / "from sqlite3 import connect as c"
        self._sqlite_modules: set[str] = {"sqlite3"}
        self._sqlite_connects: set[str] = set()

    def _add(self, line: int, what: str):
        msg = (
            f"SemanticError [{self.RULE}] (line {line}): {what}. Analysis code must not connect "
            "to or write into a database; work on the provided df and return the result. "
            "Copying data into a database is done by a transfer the user confirms."
        )
        if msg not in self.errors:
            self.errors.append(msg)

    def _is_driver(self, module: str) -> bool:
        module = module or ""
        return (module.split(".")[0] in self._DRIVER_MODULES
                or any(module == p or module.startswith(p + ".") for p in self._DRIVER_PREFIXES))

    def _literal_sql(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(v.value for v in node.values
                           if isinstance(v, ast.Constant) and isinstance(v.value, str))
        if isinstance(node, ast.Name):
            return self._string_names.get(node.id)
        if isinstance(node, ast.Call) and node.args:        # text("INSERT ...")
            return self._literal_sql(node.args[0])
        return None

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            if self._is_driver(alias.name):
                self._add(node.lineno, f"imports the database driver '{alias.name}'")
            elif alias.name == "sqlite3":
                self._sqlite_modules.add(alias.asname or alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        module = node.module or ""
        if self._is_driver(module):
            self._add(node.lineno, f"imports from the database driver '{module}'")
        elif module == "sqlite3":
            self._sqlite_connects.update(a.asname or a.name for a in node.names if a.name == "connect")
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign):
        sql = self._literal_sql(node.value) if isinstance(node.value, (ast.Constant, ast.JoinedStr)) else None
        if sql is not None:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self._string_names[target.id] = sql
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (func.id if isinstance(func, ast.Name) else "")
        owner = func.value.id if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) else ""

        if name in self._FRAME_WRITERS:
            self._add(node.lineno, f"calls .{name}(), which writes a DataFrame into a database")
        elif name in self._ENGINE_CALLS:
            self._add(node.lineno, f"calls {name}(), which opens a database connection")
        elif name in self._DB_READERS:
            self._add(node.lineno, f"calls {name}(), which connects to a database")
        elif name in self._MONGO_WRITES:
            self._add(node.lineno, f"calls .{name}(), a MongoDB write")
        elif ((name == "connect" and owner in self._sqlite_modules)
              or (isinstance(func, ast.Name) and name in self._sqlite_connects)):
            target = node.args[0] if node.args else next(
                (k.value for k in node.keywords if k.arg == "database"), None)
            if not (isinstance(target, ast.Constant) and target.value == ":memory:"):
                self._add(node.lineno, "calls sqlite3.connect() on a database file")
        elif name in ("__import__", "import_module") and node.args:
            mod = node.args[0]
            if isinstance(mod, ast.Constant) and isinstance(mod.value, str) and self._is_driver(mod.value):
                self._add(node.lineno, f"imports the database driver '{mod.value}'")

        if name in self._SQL_RUNNERS and node.args:
            sql = self._literal_sql(node.args[0])
            verb = self._sql_write_verb(sql) if sql else None
            if verb:
                self._add(node.lineno, f"runs {verb} SQL through .{name}()")
        self.generic_visit(node)


class RowIterationComplexityVisitor(ast.NodeVisitor):
    """Flags the O(N^2) row-iteration shapes on full-dataset executions.

    Two shapes, both on the frame ``main()`` is given (``df``) and only when the
    run is on the entire dataset (``analysis_fidelity == "entire_dataset"``):

    * iterating its rows one by one: ``df.iterrows()`` / ``df.itertuples()``;
    * filtering it again inside a loop over its rows (``df[mask]``,
      ``df.loc[mask]``, ``df.query(...)`` under ``for ... in df.iterrows()``,
      ``df.itertuples()``, ``df.index``, ``df[col]``, ``range(len(df))``):
      every row rescans the whole frame.

    Everything else passes, because the guard must never reject legitimate
    code: a loop over a short list (categories, column names,
    ``df[col].unique()``, ``df.groupby(...)``) that filters ``df`` once per
    group is O(k*N); ``iterrows()`` on an aggregate (``summary.iterrows()``)
    walks a few rows; a filter outside any loop is one scan.
    """

    FRAME = "df"
    #: Methods on the frame whose result is a small set of groups or keys, not its rows.
    _GROUPING = frozenset({"groupby", "unique", "drop_duplicates", "nunique", "value_counts",
                           "head", "tail", "nlargest", "nsmallest", "sample", "keys", "columns"})
    _ROW_ITERATORS = frozenset({"iterrows", "itertuples"})
    _FILTER_ACCESSORS = frozenset({"loc", "iloc"})

    def __init__(self, enforce_full_data: bool = False):
        self.enforce_full_data = enforce_full_data
        self._row_loop_depth = 0
        self.errors: list[str] = []

    def _add_error(self, msg: str):
        if msg not in self.errors:
            self.errors.append(msg)

    def _is_frame(self, node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id == self.FRAME

    def _rooted_in_frame(self, node: ast.AST) -> bool:
        """``df``, ``df[...]``, ``df.x``, ``df.f(...)`` and chains of those."""
        while True:
            if self._is_frame(node):
                return True
            if isinstance(node, ast.Attribute):
                node = node.value
            elif isinstance(node, ast.Subscript):
                node = node.value
            elif isinstance(node, ast.Call):
                node = node.func
            else:
                return False

    def _chain_methods(self, node: ast.AST) -> set:
        names: set = set()
        while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
            if isinstance(node, ast.Call):
                node = node.func
                continue
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            node = node.value
        return names

    def _iterates_frame_rows(self, iterator: ast.AST) -> bool:
        """True when a ``for`` over *iterator* visits the frame row by row."""
        if isinstance(iterator, ast.Call) and isinstance(iterator.func, ast.Name):
            if iterator.func.id == "range" and iterator.args:
                inner = iterator.args[-1]
                return (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name)
                        and inner.func.id == "len" and inner.args and self._rooted_in_frame(inner.args[0]))
            if iterator.func.id in ("enumerate", "zip", "reversed", "list", "tuple"):
                return any(self._iterates_frame_rows(a) for a in iterator.args)
            return False
        if not self._rooted_in_frame(iterator):
            return False
        # df.groupby(...), df[col].unique(), df.head(20): a few groups or rows, not N.
        return not (self._chain_methods(iterator) & self._GROUPING)

    def _is_filter_of_frame(self, node: ast.Subscript) -> bool:
        base = node.value
        if isinstance(base, ast.Attribute) and base.attr in self._FILTER_ACCESSORS:
            base = base.value
        if not self._is_frame(base):
            return False
        sl = node.slice
        return (isinstance(sl, (ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp))
                or (not isinstance(sl, ast.Constant) and self._rooted_in_frame(sl)))

    def visit_For(self, node: ast.For):
        rows = self.enforce_full_data and self._iterates_frame_rows(node.iter)
        self._row_loop_depth += int(rows)
        self.generic_visit(node)
        self._row_loop_depth -= int(rows)

    def visit_While(self, node: ast.While):
        rows = self.enforce_full_data and any(self._rooted_in_frame(n) for n in ast.walk(node.test))
        self._row_loop_depth += int(rows)
        self.generic_visit(node)
        self._row_loop_depth -= int(rows)

    def visit_Call(self, node: ast.Call):
        if self.enforce_full_data and isinstance(node.func, ast.Attribute):
            if node.func.attr in self._ROW_ITERATORS and self._is_frame(node.func.value):
                self._add_error(
                    f"PerformanceError on line {node.lineno}: DataFrame.{node.func.attr}() over the whole "
                    "dataset is too slow for full-dataset execution and risks hitting the timeout. Use "
                    "vectorized pandas/NumPy operations, groupby, merge/merge_asof, or pre-extracted NumPy "
                    "arrays (.to_numpy()) with np.searchsorted."
                )
            elif (node.func.attr == "query" and self._is_frame(node.func.value)
                  and self._row_loop_depth > 0):
                self._add_error(
                    f"PerformanceError on line {node.lineno}: df.query(...) inside a loop over df's rows "
                    "rescans the whole dataset once per row (O(N^2)). Pre-sort/group once outside the loop "
                    "or use np.searchsorted / pd.merge_asof."
                )
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        if self.enforce_full_data and self._row_loop_depth > 0 and self._is_filter_of_frame(node):
            self._add_error(
                f"PerformanceError on line {node.lineno}: Filtering DataFrame 'df[...]' inside a loop over "
                "df's rows rescans the whole dataset once per row (O(N^2)) and times out on large datasets. "
                "Pre-sort/group once outside the loop or use np.searchsorted / pd.merge_asof."
            )
        self.generic_visit(node)


def _prompt_requests_filtered_ml(user_prompt: str) -> bool:
    prompt = (user_prompt or "").lower()
    ml_terms = (
        "train", "model", "predict", "classification", "classifier", "regression",
        "machine learning", "ml", "fit", "forecast",
    )
    subset_terms = (
        "only", "where", "filter", "filtered", "subset", "rows where", "keep",
        "include", "exclude", "using rows", "use rows",
    )
    return any(term in prompt for term in ml_terms) and any(term in prompt for term in subset_terms)


def static_semantic_validator_node(state: CodingAgentState) -> dict:
    """Uses AST traversal to check for schema violations + dtype-safe .str usage."""
    if state.get("syntax_error"):
        return {}

    logger.info("--- Checking Static Semantics (Schema) ---")
    logger.info(f"--- CODE TO VALIDATE ---\n{state.get('generated_code')}\n")

    code = state.get("generated_code") or ""
    # Shared node: non-DTA coder uses "schema", DTA coder uses "source_schema".
    schema = state.get("schema") or state.get("source_schema") or {}
    # Defensive: a non-dict schema (e.g. a raw Daft/PyArrow Schema object) has
    # no .keys(); coerce it so this shared node can never crash on it.
    if not isinstance(schema, dict):
        schema = {str(f.name): str(f.dtype) for f in schema} if hasattr(schema, "__iter__") else {}

    logger.info("=== VALIDATOR SCHEMA ===")
    logger.info("%s", schema)
    logger.info("Schema type: %s", type(schema))
    known_columns = set(schema.keys())

    try:
        tree = ast.parse(code)

        # Auto-fix numeric column comparisons
        fixer = NumericStringComparisonFixer(schema)
        tree = fixer.visit(tree)
        ast.fix_missing_locations(tree)

        # Auto-fix string equality filters so whitespace-padded values still match
        # (df['sex'] == 'Female' -> df['sex'].astype(str).str.strip() == 'Female').
        ws_fixer = StringEqualityWhitespaceFixer(schema)
        tree = ws_fixer.visit(tree)
        ast.fix_missing_locations(tree)

        # Auto-fix removed/deprecated APIs when the replacement is mechanical.
        deprecated_api_fixer = DeprecatedApiFixer()
        tree = deprecated_api_fixer.visit(tree)
        ast.fix_missing_locations(tree)

        # Convert AST back to source
        code = ast.unparse(tree)

        # Persist corrected code
        state["generated_code"] = code

        logger.info("--- CODE AFTER AUTO-FIX ---")
        logger.info("\n%s", code)

        # Re-parse corrected code
        tree = ast.parse(code)

        # 1) Column existence check
        col_visitor = DataFrameColumnVisitor(known_columns)
        col_visitor.visit(tree)

        # 2) Dtype-safe check: block df['numeric_col'].str...
        str_visitor = StrAccessorOnDfVisitor(schema)
        str_visitor.visit(tree)

        # 3) Join Safety Guardrail Check
        # Try to extract multi-dataset metadata if present, else fallback
        datasets_meta = state.get("datasets_context") or state.get("multi_dataset_state") or []
        join_visitor = JoinSafetyVisitor(schema, datasets_meta)
        join_visitor.visit(tree)

        # 4) Invalid Pivot Aggregation Guardrail
        pivot_visitor = InvalidPivotAggVisitor(schema)
        pivot_visitor.visit(tree)

        # 5) Numeric column compared to string literal
        type_cmp_visitor = NumericColumnStringComparisonVisitor(schema)
        type_cmp_visitor.visit(tree)

        # 6) Object/string column compared to numeric literal
        object_numeric_cmp_visitor = ObjectColumnNumericComparisonVisitor(schema)
        object_numeric_cmp_visitor.visit(tree)

        # 7) Invalid Regex Guardrail
        regex_visitor = InvalidRegexVisitor()
        regex_visitor.visit(tree)

        # 8) Missing-value guardrail: don't silently drop sparse optional fields
        blanket_dropna_visitor = BlanketDropnaVisitor(state.get("user_prompt", ""))
        blanket_dropna_visitor.visit(tree)

        # 9) Nullable string parsing guardrail
        nullable_string_apply_visitor = UnsafeNullableStringApplyVisitor(schema)
        nullable_string_apply_visitor.visit(tree)

        # 10) Dense pairwise similarity OOM guardrail
        dense_similarity_visitor = DenseSimilarityMatrixVisitor()
        if _requires_sparse_similarity(state.get("user_prompt", "")):
            dense_similarity_visitor.visit(tree)
            dense_similarity_visitor.finalize()

        # 11) Grouped cumulative metrics must preserve grouping columns
        groupby_cumsum_visitor = GroupbyCumsumResetIndexVisitor()
        groupby_cumsum_visitor.visit(tree)

        # 12) Block large exhaustive GridSearchCV searches before execution
        grid_search_visitor = LargeGridSearchVisitor()
        grid_search_visitor.visit(tree)

        # 13) ML guardrails: categorical encoders and fabricated prediction rows
        label_encoder_visitor = LabelEncoderMisuseVisitor()
        label_encoder_visitor.visit(tree)

        synthetic_prediction_visitor = SyntheticPredictionDataVisitor()
        synthetic_prediction_visitor.visit(tree)

        # 14) ML guardrail: filtered training must warn about selection bias
        filtered_ml_visitor = FilteredMLTrainingVisitor()
        filtered_ml_visitor.visit(tree)

        # 15) Deprecated APIs that cannot be safely auto-rewritten
        deprecated_api_visitor = DeprecatedApiVisitor()
        deprecated_api_visitor.visit(tree)

        # Full-dataset O(N^2) row-iteration / loop-scan guardrail
        complexity_visitor = RowIterationComplexityVisitor(
            enforce_full_data=(state.get("analysis_fidelity") == "entire_dataset")
        )
        complexity_visitor.visit(tree)

        # 16) HARD: no database connection or write outside the transfer path.
        # Fail closed: only the transfer agent's own pipeline turns it off.
        db_write_visitor = DatabaseWriteVisitor()
        if not state.get("dta_transfer_codegen"):
            db_write_visitor.visit(tree)

        complex_loader_validation = validate_complex_loader_code(
            code,
            state.get("input_data_type"),
            primary_source=state.get("data_source_location"),
        )

        # Combine errors from both checks
        all_errors: list[str] = []
        all_errors.extend(col_visitor.errors)
        all_errors.extend(str_visitor.errors)
        all_errors.extend(join_visitor.errors)
        all_errors.extend(pivot_visitor.errors)
        all_errors.extend(type_cmp_visitor.errors)
        all_errors.extend(object_numeric_cmp_visitor.errors)
        all_errors.extend(regex_visitor.errors)
        all_errors.extend(blanket_dropna_visitor.errors)
        all_errors.extend(nullable_string_apply_visitor.errors)
        all_errors.extend(dense_similarity_visitor.errors)
        all_errors.extend(groupby_cumsum_visitor.errors)
        all_errors.extend(grid_search_visitor.errors)
        all_errors.extend(label_encoder_visitor.errors)
        all_errors.extend(synthetic_prediction_visitor.errors)
        all_errors.extend(deprecated_api_visitor.errors)
        all_errors.extend(complexity_visitor.errors)
        all_errors.extend(db_write_visitor.errors)
        all_errors.extend(
            f"SemanticError: {issue.message}"
            for issue in complex_loader_validation.issues
        )

        if (
            _prompt_requests_filtered_ml(state.get("user_prompt", ""))
            and filtered_ml_visitor.has_row_filter
            and filtered_ml_visitor.has_model_fit
            and "selection bias" not in code.lower()
        ):
            all_errors.append(
                "SemanticError: This ML prompt trains on a filtered subset of rows, but the code does not warn about "
                "severe selection bias. Print a clear selection-bias warning before fitting the model."
            )

        if all_errors:
            feedback = "\n".join(all_errors)
            logger.warning("❌ Schema/Dtype Violation Found: %s", feedback)
            return {"static_semantic_error": True, "code_validation_feedback": feedback}

        logger.info("✅ Schema check passed.")
        # The executors read code from coder_definition["code"], not
        # generated_code — so return the auto-fixed source in BOTH keys,
        # otherwise the auto-fixes above (numeric + whitespace) are discarded
        # at execution time. Returning it (rather than mutating state in place)
        # is required because the graph checkpoints state between nodes.
        result = {"static_semantic_error": False, "generated_code": code}
        if isinstance(state.get("coder_definition"), dict):
            updated_def = dict(state["coder_definition"])   # shallow copy; preserves other keys
            updated_def["code"] = code                      # the key executors read
            result["coder_definition"] = updated_def
        return result

    except Exception as e:
        logger.error(f"❌ Error during AST parsing/visit for static check: {e}")
        return {
            "static_semantic_error": True,
            "code_validation_feedback": f"AST Analysis Error: {e}. Failed static semantic checks."
        }

import io
import pandas as pd


#: Rows read from each OTHER dataset of a join for the sample run: enough for
#: keys to meet, small enough to stay a sample.
JOIN_SAMPLE_ROWS = 5000


def _dataset_sources(state: CodingAgentState) -> dict:
    """alias / file name -> readable path, for every dataset of the turn."""
    sources: dict = {}
    for meta in state.get("datasets_context") or state.get("multi_dataset_state") or []:
        if not isinstance(meta, dict):
            continue
        path = (meta.get("data_source_location") or meta.get("full_data_location")
                or meta.get("sample_data_location"))
        if not path:
            continue
        if meta.get("filename"):
            sources[os.path.basename(str(meta["filename"]))] = path
        if meta.get("alias"):
            sources[str(meta["alias"])] = path
    return sources


VALIDATION_SAMPLE_ROWS_ENV = "AVALOKA_VALIDATION_SAMPLE_ROWS"
DEFAULT_VALIDATION_SAMPLE_ROWS = 100


def validation_sample_rows() -> int:
    """Rows of the preview used for sample execution during validation."""
    raw = os.getenv(VALIDATION_SAMPLE_ROWS_ENV)
    if not raw:
        return DEFAULT_VALIDATION_SAMPLE_ROWS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning("Ignoring non-integer %s=%r", VALIDATION_SAMPLE_ROWS_ENV, raw)
        return DEFAULT_VALIDATION_SAMPLE_ROWS
    return max(2, value)


def _build_sample_dataframe(state: CodingAgentState) -> pd.DataFrame | None:
    """Construct a small DataFrame from preview/sample data for execution validation."""
    sample_text = state.get("sample_data") or ""
    dataframe: pd.DataFrame | None = None

    if sample_text:
        try:
            dataframe = pd.read_csv(io.StringIO(sample_text))
        except Exception as exc:
            logger.warning("Failed to parse sample_data CSV string: %s", exc)

    if (dataframe is None or dataframe.empty) and state.get("uploaded_csv_preview"):
        preview_rows = state["uploaded_csv_preview"]

        # The preview may be persisted as a JSON string (see app/api/helpers.py).
        if isinstance(preview_rows, str):
            try:
                preview_rows = json.loads(preview_rows)
            except (ValueError, TypeError):
                preview_rows = []

        if isinstance(preview_rows, list) and preview_rows:
            # uploaded_csv_preview comes in two shapes:
            #   1. list[dict] -> each row already keyed by column name.
            #   2. list[list] -> a header row followed by positional value rows.
            if isinstance(preview_rows[0], dict):
                dataframe = pd.DataFrame(
                    [row for row in preview_rows if isinstance(row, dict) and row]
                )
            else:
                headers = preview_rows[0]
                records = preview_rows[1:]
                dataframe = pd.DataFrame(records, columns=headers)

    if dataframe is None or dataframe.empty:
        return None

    # How many rows the generated code is validated against.
    #
    # This was 2. Two rows keeps execution cheap, but it makes every
    # shape-based postcondition unobservable: a group-by over two rows can
    # legitimately return two rows, so "did this actually aggregate?" cannot be
    # asked, and a window/resample/pivot result is degenerate rather than
    # representative. Contract checking needs enough rows for the result shape
    # to mean something. A deterministic prefix of the preview keeps runs
    # reproducible -- the sample is still the same rows every time.
    return dataframe.head(validation_sample_rows()).reset_index(drop=True)

def execute_code_node(state: CodingAgentState) -> dict:
    """Executes the 'main' function from the generated code against the sample data."""
    if state.get("syntax_error") or state.get("static_semantic_error"):
        return {
            "execution_stdout": "",
            "execution_stderr": "Skipped execution due to validation errors.",
            "execution_error": "Validation failed.",
            "execution_output_data": None
        }
    logger.info("--- Executing Code ---")
    code = state["generated_code"]
    sample_df = _build_sample_dataframe(state)

    if sample_df is None or sample_df.empty:
        logger.error("Sample data unavailable for execution validation.")
        return {
            "execution_stdout": "",
            "execution_stderr": "Sample data unavailable for execution.",
            "execution_error": "Sample data unavailable for execution",
            "execution_output_data": None
        }

    # Model-written code never runs in this process, where it could read every
    # secret in os.environ and every module global: app/executor/sample.py runs
    # it in the executor when one is configured (compose, Helm), else in a
    # child with the scrubbed environment, ``python -I`` and time and memory
    # limits. The script repeats the old in-process steps exactly: one exec
    # scope with ``pd``, __name__ deliberately not "__main__" so the script's
    # entry block (which reads the full dataset and writes the real output)
    # stays inert, bind_main_frames for a join written as
    # main(df_customers, df_orders), and stdout/stderr captured around main() only.
    from app.executor.sample import run_main_on_sample
    return run_main_on_sample(code, sample_df, _dataset_sources(state),
                              state.get("data_source_location"), JOIN_SAMPLE_ROWS)

def contract_validator_node(state: CodingAgentState) -> dict:
    """Check the executed result against the blueprint's own acceptance criteria.

    This is the deterministic semantic gate the pipeline did not have. Before
    it, the only semantic check was ``logical_semantic_validator_node``, an LLM
    reviewer that in the default configuration cannot block at all: any verdict
    other than confirmed fabrication is downgraded to ``logical_semantic_error:
    False`` with the rationale kept as advisory notes. So a result that was
    simply wrong -- raw rows returned for an aggregation, a duplicated group
    key, a rate outside [0, 1] -- passed straight through to the user.

    The contract is stated by the blueprint for this specific task, so checking
    it adds no general rule to memorise and costs no tokens.

    Silent by design when there is nothing trustworthy to check: no contract, no
    successful execution, or an empty result all return ``{}`` and leave the
    pipeline exactly as it was.
    """
    if state.get("syntax_error") or state.get("static_semantic_error"):
        return {}

    raw_contract = state.get("coder_contract")
    if not raw_contract:
        return {}

    if state.get("execution_error"):
        # The code did not produce a result to check; the execution feedback
        # path owns that failure.
        return {}

    records = state.get("execution_output_data")
    if not isinstance(records, list) or not records:
        return {}

    try:
        contract = BlueprintContract.parse(raw_contract)
    except ContractError as exc:
        logger.info("Stored blueprint contract is unreadable (%s); skipping check.", exc)
        return {}

    try:
        result_df = pd.DataFrame(records)
    except Exception as exc:  # noqa: BLE001 - never let the gate crash the graph
        logger.warning("Could not rebuild result frame for contract check: %s", exc)
        return {}

    source_df = _build_sample_dataframe(state)
    # The sample is the result's input only when main() used just the frame it
    # was given. Code that reads the files itself (a union, a join) returns a
    # result built from the full data; comparing it with the sample's groups
    # rejected correct per-group results with a false reason (rc18b).
    source_is_input = not code_reads_own_data(state.get("generated_code") or "")

    logger.info("--- Checking blueprint contract ---")
    try:
        report = evaluate_contract(contract, result_df, source_df,
                                   question=state.get("user_prompt") or "",
                                   source_is_input=source_is_input,
                                   source_is_sample=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contract check raised (%s); treating as no violation.", exc)
        return {}
    violations = report.violations
    # Recorded either way, so a trace shows where an exact row count came from
    # and which stated postconditions were advisory rather than enforced.
    recorded = {
        "contract_advisories": [{"rule": a.rule, "detail": a.detail} for a in report.advisories],
        "contract_row_count": report.row_count.to_dict() if report.row_count else None,
        "contract_bounds": [b.to_dict() for b in report.bounds],
    }

    if not violations:
        logger.info("Result satisfies the blueprint contract.")
        return {"contract_error": False, "contract_violations": [], **recorded}

    feedback = format_violations(violations, contract)
    logger.warning(
        "Result violates the blueprint contract: %s",
        "; ".join(v.rule for v in violations),
    )
    return {
        "contract_error": True,
        "contract_violations": [{"rule": v.rule, "detail": v.detail} for v in violations],
        "code_validation_feedback": feedback,
        **recorded,
    }


_MALFORMED_VERDICT = object()


def _read_verdict_flag(reply: dict, key: str):
    """Read one reviewer verdict key by type, not by truthiness.

    JSON mode guarantees valid JSON, not correct types: a reviewer that
    answers ``"is_logically_correct": "false"`` has said "not correct", and
    truthiness reads that string as approval.

    Returns ``True`` / ``False`` for a JSON boolean, for the strings
    "true" / "false" (any case, surrounding whitespace ignored) and for the
    integers 1 / 0; ``None`` when the key is absent or null (the model did not
    say; callers treat that as before, i.e. not true); and
    ``_MALFORMED_VERDICT`` for anything else, which is no verdict either way.
    """
    value = reply.get(key)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return value == 1
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return _MALFORMED_VERDICT


def logical_semantic_validator_node(state: CodingAgentState) -> dict:
    """Uses an LLM to check if the code logically fulfills the user prompt."""
    if state.get("syntax_error") or state.get("static_semantic_error"):
        return record_logical_verdict(LogicalReviewDecision.SKIPPED_UPSTREAM_ERROR)
    logger.info("--- Checking Logic with LLM Reviewer ---")
    logger.info(f"--- CODE TO VALIDATE ---\n{state.get('generated_code')}\n")

    if validator_llm is None:
        logger.info("Skipping LLM review because GROQ_API_KEY_CODING_AGENT is not configured.")
        return {"logical_semantic_error": False, "code_validation_feedback": "APPROVED",
                **record_logical_verdict(LogicalReviewDecision.SKIPPED_NO_REVIEWER)}
    
    # strict_mode = os.getenv(STRICT_LOGIC_ENV, "0") == "1"
    # #  include output preview to reduce hallucinations
    # output_preview = state.get("execution_output_preview") or []
    # output_cols = list(output_preview[0].keys()) if output_preview else []

    strict_mode = os.getenv(STRICT_LOGIC_ENV, "0") == "1"

    # Include execution output info to reduce hallucinations (safe guards added)
    output_preview = state.get("execution_output_preview") or []
    output_cols: list[str] = []

    if (
        isinstance(output_preview, list)
        and len(output_preview) > 0
        and isinstance(output_preview[0], dict)
    ):
        output_cols = list(output_preview[0].keys())

    output_preview_text = "[]"
    try:
        # Keep it bounded and JSON formatted for the reviewer
        output_preview_text = json.dumps(output_preview[:2], indent=2)
    except Exception:
        output_preview_text = str(output_preview[:2])

    
    # prompt = f"""You are an expert Python code reviewer. 
    # Validate if the code logically and completely fulfills the user's requirements, taking into account the code's output.
    # **User Requirements:**
    # {state['user_prompt']}

    # **Code to Review:**
    # ```python
    # The reviewer was never told which columns exist, so it guessed from the
    # domain ("an ICU dataset probably has no 'cirrhosis' column") and flagged
    # real columns as invented. Give it the authoritative list.
    _schema = state.get("schema") or state.get("source_schema") or {}
    _schema_cols = (
        [str(c) for c in _schema.keys() if str(c).strip()]
        if isinstance(_schema, dict) else []
    )
    columns_text = ", ".join(_schema_cols) if _schema_cols else "(schema unavailable)"
    output_cols_text = ", ".join(output_cols) if output_cols else "(no output columns)"

    prompt = f"""
    You are an expert Python code reviewer.

    IMPORTANT RULES:
    - Only validate EXPLICIT user requirements. Do NOT demand extra defensive handling the user did not ask for WHEN THE CODE ALREADY RAN CLEANLY.
    - BUT a run that actually crashed is always a failure: if the Exception or STDERR field below shows a real error (e.g. ZeroDivisionError, KeyError, ValueError from a real bug), set is_logically_correct=false and explain the fix.
    - The sample run uses only 2 rows. Warnings such as "Mean of empty slice" or "ConstantInputWarning" are artifacts of that tiny sample, not errors.
    - If the Exception field says sample data was unavailable, the code was never executed — judge it on its own merits and do NOT count the missing sample as a failure.
    - FABRICATION IS A LOGICAL ERROR. Set is_fabricated=true AND is_logically_correct=false when the code invents a formula, magic constants, thresholds, or category/label mappings for a metric, brand, entity, or column that is NOT in the dataset, NOT defined by the user or by the planner-approved interpretation below, AND not derivable from existing columns by a standard, universally-known definition. Fabricated logic is wrong even if the code runs without error, because it emits confident but meaningless numbers.
    - A column that appears in the DATASET COLUMNS list below EXISTS. Using it is never fabrication, even if you would not expect it in this kind of dataset. Only call a column missing or invented if it is absent from that list.
    - NOT fabrication (never flag these): a rate computed as the mean of a 0/1 column; deciles/quantiles via qcut; hour/day-of-week/month derived from an existing timestamp column; pivot/crosstab/groupby over existing columns; descriptive bin labels for a binning the user requested; outlier cutoffs derived from the data itself (IQR fences, percentiles, z-scores); comments that restate the plan's stated interpretation; code that raises ValueError instead of computing an undefined metric (judge whether refusing was appropriate — a refusal is not an invented formula).
    - Use the execution output preview/columns to confirm claims about missing columns.

    DATASET COLUMNS (authoritative):
    {columns_text}

    User Requirements:
    {state.get("user_prompt", "")}

    Planner-approved interpretation (assumptions stated here are sanctioned, not fabricated):
    {state.get("plan", "")}

    Code to Review:
    ```python
    {state['generated_code']}
    ```
    **Execution Results:**
    - STDOUT:
    ```
    {state.get('execution_stdout', 'No output.')}
    ```
    - STDERR:
    ```
    {state.get('execution_stderr', 'No errors.')}
    ```
    - Exception:
    ```
    {state.get('execution_error', 'No exception.')}
    ```
    - Output columns: {output_cols_text}
    - Output preview (2-row sample run):
    {output_preview_text}

    OUTPUT COMPLETENESS:
    - The user sees ONLY the DataFrame returned by main(df). Values that are only
      printed to STDOUT are invisible to the user.
    - List in "missing_outputs" every value the user EXPLICITLY asked for (for example
      "total row count", "number of duplicate rows", "negative billing amounts") that is
      not a column or row of the returned DataFrame, including values that appear only
      in print() output. Use [] when everything requested is in the returned DataFrame.
    - Do not list things the user did not ask for.
    - Only list computed VALUES that are absent. Do NOT list commentary, summaries,
      rankings, comparisons or explanations ("point out which ...", "comment on ...",
      "summarise ...") when the numbers they need are already in the returned table:
      a separate step writes the chat answer from that table.

    Does the code meet all requirements, avoid inventing undefined logic, and run without unexpected errors?
    {{
      "is_logically_correct": <true_or_false>,
      "is_fabricated": <true_or_false>,
      "missing_outputs": [<requested values not in the returned DataFrame>],
      "rationale": "<Your reasoning. If false, provide clear, actionable feedback for the developer.>"
    }}
    """
    messages = [SystemMessage(content="You are a python code reviewer."), HumanMessage(content=prompt)]
    try:
        response = validator_llm.invoke(messages)
    except Exception:
        # Instrumentation only: count the failed call, then let it propagate as before.
        record_logical_verdict(LogicalReviewDecision.NO_VERDICT_LLM_ERROR)
        raise
    logger.info("Validator LLM answered: %s", describe_response(response))
    logger.info(f"--- LLM CODE REVIEW RESPONSE ---\n{response}\n")
    try:
        raw_content = _coerce_message_content(response.content)
        review = _extract_json_dict(raw_content)
        if review is None:
            raise json.JSONDecodeError("Reviewer output was not valid JSON.", raw_content, 0)
        logger.info(f"--- LLM REVIEW ---\n{review}\n")
        verdict_correct = _read_verdict_flag(review, "is_logically_correct")
        verdict_fabricated = _read_verdict_flag(review, "is_fabricated")
        # Each verdict is read on its own: an unreadable one is no verdict for
        # that key only. Recorded as read (None when unreadable), never acted on.
        correctness_unreadable = verdict_correct is _MALFORMED_VERDICT
        fabrication_unreadable = verdict_fabricated is _MALFORMED_VERDICT
        judged_correct = None if correctness_unreadable else bool(verdict_correct)
        judged_fabricated = None if fabrication_unreadable else bool(verdict_fabricated)
        recheck_ran = False
        recheck_confirmed = None
        # Returned when the correctness verdict parsed as JSON but is unusable:
        # handled exactly like an unparseable reply (neither approval nor rejection).
        no_correctness_verdict = {
            "logical_semantic_error": False,
            "code_validation_feedback": "Reviewer response unparsable; skipping logical validation.",
        }
        # A readable is_fabricated=true stands on its own and still goes to the
        # recheck below; without one there is nothing readable to act on.
        if correctness_unreadable and verdict_fabricated is not True:
            logger.error("Reviewer verdict was not a boolean; skipping logical validation.")
            return {
                **no_correctness_verdict,
                **record_logical_verdict(
                    LogicalReviewDecision.NO_VERDICT_MALFORMED_VALUE,
                    judged_fabricated=judged_fabricated),
            }
        if verdict_correct is True:
            logger.info("✅ Logic is correct.")
            return {"logical_semantic_error": False, "code_validation_feedback": "APPROVED",
                    **record_logical_verdict(
                        LogicalReviewDecision.APPROVED,
                        judged_correct=judged_correct, judged_fabricated=judged_fabricated)}
        # else:
        #     feedback = review.get("rationale", "No rationale provided.")
        #     logger.warning(f"❌ Logic is flawed: {feedback}")
        #     return {"logical_semantic_error": True, "code_validation_feedback": feedback}
        else:
            feedback = review.get("rationale", "No rationale provided.")
            logger.warning("❌ Logic reviewer flagged: %s", feedback)

            # Fabricated logic always blocks, even in default mode: invented formulas
            # / magic constants / category mappings must never be silently approved
            # and shipped as confident-but-meaningless numbers. (Runtime crashes are
            # handled by the execution feedback loop, not this pre-execution node.)
            is_fabricated = verdict_fabricated is True

            # A fabrication block must survive a second independent judge pass:
            # the small reviewer model flakes on standard derivations (grouped
            # rates, crosstabs), and a misfire here is terminal for the user.
            # Genuine fabrication (invented mappings, magic constants) verdicts
            # are stable across calls and still confirm; flaky misfires do not.
            if is_fabricated and not strict_mode:
                try:
                    recheck_ran = True
                    recheck_resp = validator_llm.invoke(messages)
                    recheck = _extract_json_dict(_coerce_message_content(recheck_resp.content)) or {}
                    # A malformed recheck value neither confirms nor approves,
                    # the same as a recheck reply that did not parse.
                    recheck_fabricated = _read_verdict_flag(recheck, "is_fabricated")
                    recheck_confirmed = (
                        None if recheck_fabricated is _MALFORMED_VERDICT else bool(recheck_fabricated)
                    )
                    fabrication_unreadable = recheck_fabricated is _MALFORMED_VERDICT
                    if recheck_fabricated is not True:
                        logger.warning(
                            "Fabrication verdict NOT confirmed on recheck; treating as soft flag."
                        )
                        is_fabricated = False
                        if _read_verdict_flag(recheck, "is_logically_correct") is True:
                            logger.info("✅ Recheck approved the code outright.")
                            return {"logical_semantic_error": False, "code_validation_feedback": "APPROVED",
                                    **record_logical_verdict(
                                        LogicalReviewDecision.APPROVED_ON_RECHECK,
                                        judged_correct=judged_correct, judged_fabricated=judged_fabricated,
                                        recheck_ran=recheck_ran, recheck_confirmed=recheck_confirmed)}
                except Exception:
                    logger.exception("Fabrication recheck failed; keeping original verdict.")

            # Requested values missing from the returned DataFrame (often computed
            # but only print()-ed): the user would get a confident answer without
            # them, and the narrator would describe a table that omits them.
            # Send back once; after that, accept the code as before.
            missing_outputs = [
                str(m).strip() for m in (review.get("missing_outputs") or [])
                if str(m).strip()
            ] if isinstance(review.get("missing_outputs"), list) else []
            attempts = int(state.get("retry_count") or 0)
            block_incomplete = os.getenv(INCOMPLETE_OUTPUT_ENV, "1").lower() not in ("0", "false", "no")
            if missing_outputs and not (block_incomplete and not is_fabricated
                                        and attempts <= INCOMPLETE_OUTPUT_MAX_ATTEMPTS):
                logger.info(
                    "Incomplete output noted but not blocked (attempt=%d, max=%d, enabled=%s, "
                    "fabricated=%s): %s", attempts, INCOMPLETE_OUTPUT_MAX_ATTEMPTS,
                    block_incomplete, is_fabricated, ", ".join(missing_outputs),
                )
            if (missing_outputs and block_incomplete and not is_fabricated
                    and attempts <= INCOMPLETE_OUTPUT_MAX_ATTEMPTS):
                logger.warning(
                    "Blocking code (incomplete output: %s) and returning it to the coder "
                    "(attempt %d).", ", ".join(missing_outputs), attempts,
                )
                return {
                    "logical_semantic_error": True,
                    "code_validation_feedback": (
                        "The returned DataFrame is missing values the user asked for: "
                        + "; ".join(missing_outputs)
                        + ". Put every requested value into the DataFrame that main(df) "
                        "returns (as columns, or as rows of a summary table). Values only "
                        "printed with print() are not shown to the user. Reviewer notes: "
                        + feedback
                    ),
                }

            # STRICT MODE, or a fabricated result: block and send feedback to coder.
            if strict_mode or is_fabricated:
                reason = "fabricated logic" if is_fabricated else "strict mode"
                logger.warning("Blocking code (%s) and returning feedback to coder.", reason)
                # Strict mode blocks any "not correct" verdict, fabricated or not,
                # and runs no recheck; otherwise the block is a fabrication one.
                if strict_mode:
                    decided_by = LogicalReviewDecision.BLOCKED_STRICT_MODE
                elif recheck_confirmed:
                    decided_by = LogicalReviewDecision.BLOCKED_FABRICATION_CONFIRMED
                else:
                    decided_by = LogicalReviewDecision.BLOCKED_FABRICATION_RECHECK_FAILED
                return {
                    "logical_semantic_error": True,
                    "code_validation_feedback": feedback,
                    **record_logical_verdict(
                        decided_by,
                        judged_correct=judged_correct, judged_fabricated=judged_fabricated,
                        recheck_ran=recheck_ran, recheck_confirmed=recheck_confirmed),
                }

            # Fabrication was not confirmed and correctness was never readable:
            # still no verdict, not an overrule of a "not correct".
            if correctness_unreadable:
                return {
                    **no_correctness_verdict,
                    **record_logical_verdict(
                        LogicalReviewDecision.NO_VERDICT_MALFORMED_VALUE,
                        judged_fabricated=judged_fabricated,
                        recheck_ran=recheck_ran, recheck_confirmed=recheck_confirmed),
                }

            # DEFAULT MODE (soft flags only): do NOT block pipeline; don't trigger stub fallback
            return {
                "logical_semantic_error": False,
                "code_validation_feedback": "APPROVED",
                "logical_review_feedback": feedback,  # store notes separately
                **record_logical_verdict(
                    LogicalReviewDecision.SOFT_FLAG_FABRICATION_UNREADABLE if fabrication_unreadable
                    else LogicalReviewDecision.SOFT_FLAG_DEFAULT_MODE,
                    judged_correct=judged_correct, judged_fabricated=judged_fabricated,
                    recheck_ran=recheck_ran, recheck_confirmed=recheck_confirmed),
            }
    except (json.JSONDecodeError, AttributeError) as exc:
        logger.error(f"Reviewer LLM failed to return valid JSON: {exc}")
        return {
            "logical_semantic_error": False,
            "code_validation_feedback": "Reviewer response unparsable; skipping logical validation.",
            **record_logical_verdict(LogicalReviewDecision.NO_VERDICT_UNPARSEABLE),
        }



def database_write_errors(code: str) -> list[str]:
    """The NoDatabaseWrites (HARD) findings for ``code``, checked on their own.

    For a caller that may skip the other validators -- save-and-execute with
    ``run_validation: false`` -- but must never skip this one: it is a safety
    rule, not a quality check. Code that does not parse yields nothing here; it
    cannot run either, and the executor reports why.
    """
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return []
    visitor = DatabaseWriteVisitor()
    visitor.visit(tree)
    return list(visitor.errors)


def run_code_validation(
    state: CodingAgentState,
    *,
    run_sample_execution: bool = True,
) -> dict:
    """
    Validate code the same way the coding subgraph validates generated code:
        1) syntax check (also blocks input()/assumed-weekday filters)
        2) static-semantic AST checks (also applies numeric/whitespace/deprecated-API
           auto-fixes and returns the fixed source)
        3) optional sample run of main(df) on a tiny frame to catch runtime errors

    Returns:
        {"ok": bool, "feedback": Optional[str], "code": str, "stage": Optional[str]}
    """
    code = state.get("generated_code") or (state.get("coder_definition") or {}).get("code") or ""
    if not code.strip():
        return {"ok": False, "feedback": "No code was provided.", "code": code, "stage": "input"}

    working = dict(state)
    working["generated_code"] = code
    if not isinstance(working.get("coder_definition"), dict):
        working["coder_definition"] = {"code": code}
    working["syntax_error"] = False
    working["static_semantic_error"] = False

    syn = syntactic_validator_node(working)
    working.update(syn)
    if syn.get("syntax_error"):
        return {"ok": False, "feedback": syn.get("code_validation_feedback"),
                "code": working.get("generated_code", code), "stage": "syntax"}

    sem = static_semantic_validator_node(working)
    working.update(sem)
    if sem.get("static_semantic_error"):
        return {"ok": False, "feedback": sem.get("code_validation_feedback"),
                "code": working.get("generated_code", code), "stage": "static_semantic"}

    fixed_code = working.get("generated_code") or code

    if run_sample_execution:
        exec_res = execute_code_node(working)
        err = exec_res.get("execution_error")
        _benign = {
            "Execution returned an empty DataFrame.",
            "Sample data unavailable for execution",
            "Sample data unavailable for execution.",
            "Validation failed.",
        }
        if err and err not in _benign:
            return {"ok": False, "feedback": err, "code": fixed_code, "stage": "sample_execution"}

    return {"ok": True, "feedback": None, "code": fixed_code, "stage": None}