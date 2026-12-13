# Avaloka AI 2.0 — User Guide

**Document version 2.0 · Applies to Avaloka 2.0**

---

## About this guide

This is the **hands-on guide**: what you click, what you type, and what you see
back. It walks through Avaloka the way you actually meet it — sign in, upload a
file, ask a question, watch a team of agents work on it, connect your own
storage, train a model.

Avaloka 2.0 is a new major release, not a refresh of 1.0. The first chapter says
what changed; the rest of the guide is written for 2.0 from the start.

If you want the complete capability and integration reference instead — every
format, every endpoint, every edition gate — read the
[Technical User Guide](TECHNICAL_USER_GUIDE.md). The two are companions: this
one shows you the product, that one specifies it.

> **A note on screenshots.** This guide describes the interface in words. A
> screenshot taken against an older build is worse than none — you trust it and
> then cannot find the control it shows — so none are included until they are
> captured against the 2.0 interface.

> **A note on what is checked.** Everything in this guide was read from the
> 2.0 code and release notes. It was not walked through in a running install
> for this edition of the guide, so if a screen looks different from the
> description, trust the screen and tell us.

---

## 1. What is new in 2.0

Avaloka 1.0 was one analysis pipeline behind a chat. Avaloka 2.0 is a **team of
agents you can watch, direct, and check**, and it runs on infrastructure you
own.

| New in 2.0 | In one line | Chapter |
| --- | --- | --- |
| **Ask one question** | The **Ask** page in the left rail: drop a file or pick a sample, see its profile, ask one question, and get a checked report you can download, with every number computed by tested code | [4](#asking-one-question-the-ask-page) |
| **The swarm** | Ask Avaloka to clone itself: several copies each take a share of your data, and she merges what they bring back. Open in every edition | [8](#8-the-swarm) |
| **The Swarm page** | A page of its own to start a mission on a sample or on **your own uploads**, and watch it live | [8](#8-the-swarm) |
| **Agent trace** | See every step each agent took — decisions, calculations, model calls, hand-offs — and a graph of what the plan actually did to your data | [9](#9-seeing-how-an-answer-was-made) |
| **Recovery (replanning)** | When generated code fails on your full data, Avaloka diagnoses it, repairs the data or the code, and tells you exactly what it changed. It asks before it fills in your missing values | [10](#10-when-a-run-fails-recovery) |
| **Isolated code execution** | Code a model writes runs in a separate executor with no route to your databases or the internet and no secrets | [13](#13-memory-privacy-and-local-models) |
| **Large files through your own storage** | Files over 100 MB are read from a cloud connection — Google Cloud Storage, AWS S3, Azure Blob, or an S3-compatible store you run, such as SeaweedFS or MinIO — and run as background jobs | [6](#6-large-files-and-connections) |
| **Your dataset catalog** | Every dataset you have used is remembered by name and version; ask for it again by name in chat or from the command line | [7](#7-your-dataset-catalog) |
| **Memory that stays in its conversation** | What you teach Avaloka in one conversation no longer leaks into another. Embeddings are computed locally by default | [13](#13-memory-privacy-and-local-models) |
| **Local models** | Run the whole thing on a model on your own machine, with no cloud model at all; the default local model is IBM Granite 4.0 3B | [13](#13-memory-privacy-and-local-models) |
| **A real swarm command line** | `avaloka coordinate` runs the same swarm from the terminal, and `avaloka catalog` manages your datasets | [8](#8-the-swarm), [7](#7-your-dataset-catalog) |

Also in 2.0, and covered in the Technical User Guide rather than here:
a benchmark harness with published, reproducible results; an agent that answers
questions across PostgreSQL, MongoDB, SQLite and DuckDB in the benchmark
harness; and a library of tested analysis recipes, an outcome-report format and
a catalogue of 112 analysis skills for developers.

### What is not switched on yet

Some 2.0 work is in the product as building blocks, not yet as screens. Being
plain about it saves you looking for buttons that are not there:

- **Outcome reports as a product, the 112 skills and the data agent** are
  libraries developers can call. The Ask page uses the recipes and the report
  format underneath, but there is no button, chat command or command-line
  command for the skills or the data agent yet, and the Ask page has no
  "what if" sliders, saved reports, share links or payment step.
- **A shared team catalog** is declared for the Enterprise edition and answers
  "not available in this build yet" there. Your personal catalog works in every
  edition.

---

## 2. Core concepts

Avaloka is an AI team of data scientists you direct in plain language. Give it a
dataset and ask for what you want — *"find the fastest-growing channels"*,
*"move this into my warehouse"*, *"train a model to predict churn"* — and
Avaloka plans the analysis, writes and checks the code, runs it, and shows you
the results.

You never have to write code, and nothing important happens without your
say-so: you review plans and approve decisions along the way. One conversation
can carry a dataset the whole distance — from a raw file, to cleaned and
reshaped data, to charts and insights, to a trained model you can query for
predictions.

### What you can do

| | |
| --- | --- |
| **Analyze** | Upload a dataset and ask questions in plain English. Each answer arrives as a new dataset you can keep refining. |
| **Visualize** | Charts appear automatically in the Auto Insights panel — chosen to fit your data, no configuration needed. |
| **Swarm** | Have several copies of Avaloka each take a share of the data, then merge their findings. |
| **Check the work** | Open the agent trace to see what every agent did, step by step. |
| **Move data** | Register a database or cloud bucket as a connection, then ask Avaloka to transfer your dataset there, transforming it on the way. |
| **Model and predict** | Ask Avaloka to train a model, approve its plan, then test predictions in chat or from the Inference Panel. |
| **Stay in context** | Avaloka remembers your data's structure, your preferences and your past results, within the conversation they came from. |

### How it works

Behind the chat is a team of specialised agents led by a **Planner** — the agent
you are actually talking to. When you send a prompt, the Planner decides what
needs to happen and delegates: a **Coder** writes the Python, a **Validator**
checks it against your data's real structure and sends it back for fixes if
anything is off, an **Execution** agent runs it in an isolated executor, and a
**Visualization** agent turns results into charts. If a run fails, a
**Recovery** step diagnoses it. Specialist agents handle transfers and model
training, and heavy workloads run on a compute cluster rather than in your
session.

You do not manage any of this. It is worth knowing because the trace (chapter
9) shows these agents by name, and because it explains Avaloka's rhythm: a
moment of planning, then code, checks, execution, and results.

### Your workspace

| Area | What it is |
| --- | --- |
| **Dashboard** | Home base — files left, data and results centre, AI Assistant alongside |
| **Upload File / File History** | Add datasets and revisit earlier ones |
| **Data Profile & Statistics** | An automatic summary of each dataset: columns, types, missing values |
| **AI Assistant** | The chat panel where everything happens. Each file gets its own thread, listed under **Chats** |
| **Auto Insights** | Automatically generated charts for whatever data you are viewing |
| **Swarm** | The swarm page, in the left rail |
| **Agent trace** | A button on every analysis, opening the step-by-step record |
| **SQL Datastore / Cloud Dataset** | Register connections to databases and cloud buckets |
| **Inference Panel** | Query your trained models for predictions |

### Words this guide uses

- **Dataset** — the analyzable data behind a file you uploaded or a source you connected. Every analysis produces a new one.
- **Prompt** — a plain-English request you type into the chat.
- **Plan** — Avaloka's proposed course of action, shown for review before big steps like model training.
- **Connection** — a saved link to a database or cloud bucket, referred to by a short alias you choose.
- **Transfer** — moving a dataset into a connection, with optional transformations on the way.
- **Mission** — one swarm run: a goal, a dataset and a number of clones.
- **Clone** — one copy of Avaloka working a share of the data in a mission.
- **Trace** — the recorded steps of an analysis or a mission.
- **Model / run ID** — a trained predictor, and the receipt identifying the exact training run that produced it.
- **Session** — your current working context: your chat threads and what Avaloka currently remembers.

---

## 3. Getting started

### Before you begin

You will need a modern browser — Chrome, Edge, Firefox, or Safari, kept
reasonably up to date. Self-hosting instead? See [INSTALL.md](INSTALL.md).

### Signing in

How you sign in depends on how Avaloka is run for you.

**On a hosted or organisation workspace, there is no password.** Avaloka signs
you in with an emailed link — a magic link.

1. Open the Avaloka sign-in page.
2. Type your email address into the single **Enter your email** field.
3. Submit it. You will see **"Check your email for the magic link"**.
4. Open the email and click the link. You land back in Avaloka, already signed
   in, and the workspace loads.

Because of that:

- **There is no sign-up form.** Access comes from an invitation. If your
  organisation already has a workspace, ask your administrator to invite you.
  Submitting an email that has no account will not create one.
- **There is no "Forgot password?", and nothing to reset.** If you cannot get
  in, the question is whether the link reached your inbox — check spam, and
  check you used the same address the invitation went to.
- **There is no "Remember me".** Your browser holds the session until it
  expires or you sign out. On a shared machine, sign out — the `/logout` route
  does it, and it clears local and session storage as well as the session.

**On a single-user install you run yourself** (the Docker quickstart), Avaloka
can run in local-account mode instead: one account, signed in with an **email
and a password** that the installer generates. `scripts/quickstart.sh password`
prints it. The sign-in page shows a password field in this mode. If your
account has been deactivated, the page says so rather than silently failing.

First time in, you will see an onboarding flow and an empty workspace.

---

## 4. Working with data

### Uploading a file

Click **Upload File**. The upload box lists the formats your install accepts;
the list comes from the server, so it is always the real one. It includes
**CSV, TSV, Excel (`.xlsx`, `.xls`), JSON and JSON Lines, XML, Parquet, Avro and
ORC**, and also PDFs, images and video, which are read as documents rather than
tables (video is not supported on the compute cluster). A format Avaloka knows but cannot take as an upload (Delta Lake,
Iceberg and similar table formats) is named with the reason; for those,
register the folder where it lives instead (chapter 6).

**The limit is 100 MB per file.** A file over the limit is refused before it
uploads, with a message that says so and points to the way around it:
connect your own storage (chapter 6). You can select several files at once; on a
hosted plan a single upload is capped at **10 files and 200 MB in total** (the
Free plan: 100 MB in total). Files uploaded together are grouped as one catalog
entry rather than appearing as a scatter of separate datasets.

The per-file limit is the same on a hosted plan and on a machine you run
yourself. If you run Avaloka, your administrator can raise it, and Avaloka also
refuses a file that would not fit on the server's disk or memory, saying which.

The left panel lists everything you have uploaded; clicking a file opens the
dataset.

> A workbook with several sheets: the upload reads the longest sheet. To
> analyse another sheet, save it as its own file and upload that.

### Reading the Data Profile

The moment a dataset arrives, Avaloka gets to know it — counting and typing
every column, measuring what is missing, and explaining what each column means.
The result appears before you have asked a single question.

Every upload runs the same pipeline automatically:

1. **Upload** — the file lands in Avaloka's storage.
2. **Sampling** — a portfolio of representative samples is built so browsing and reasoning stay fast.
3. **Profiling** — every column is measured: type, missing values, distinct values, ranges.
4. **AI analysis** — column meanings and readiness are explained.

Click **Show More** for the full briefing:

- **Score and reasoning** — why the readiness score is what it is
- **Key Relationships** — pairs of columns expected to move together
- **Red Flags** — problems to know about before you trust your results
- **Quick Wins** — small clean-up steps worth doing first

### Prompting

Instead of building formulas, ask for what you want. Avaloka creates a plan
based on your prompt and decides which agents are needed — ask it to train a
model and the Model Training agent is routed in; ask it to reshape a dataset and
the Coder and Validator handle it.

Try something concrete:

> "Identify the fastest-growing channels by comparing subscribers_for_last_30_days to total subscribers. List the top 20 and include Youtuber, category, Country, subscribers, and subscribers_for_last_30_days."

When Avaloka finishes, the result appears in the output view as a **new
dataset**. Your original is untouched — every analysis produces a new dataset you
can keep refining. If a prompt produces no dataset — a question answered in
prose, for example — you will see the answer in the chat area instead.

### Asking one question (the Ask page)

The **Ask** page answers one bounded question about one file, without a
conversation.

1. Open **Ask** in the left rail, drop a file or pick one of the three samples,
   and read the profile it shows (rows, columns, what is missing, quality
   concerns).
2. Type one question, for example *"How does revenue trend by month?"*, *"What
   is related to revenue?"* or *"Which region is the biggest?"*, and press
   **Ask**.
3. You get one of four results:
   - **A report**: a headline, the figures, the checks that were run on your
     data, and the limits of the answer, with downloads as an interactive page
     (.html), Markdown and a notebook (.ipynb) that reproduces it.
   - **A qualified report**: the same, with a note that it is weaker than it
     looks, for example because only a sample of a large file was used or a
     check raised a caveat. Read the note.
   - **One question back**, when the file has several columns that could fit
     (for example two numbers to trend). Choose one and the analysis runs.
   - **A plain-words refusal**, for example "this needs a date column". Nothing
     is guessed.

How it works: ten analysis types are built in (profile, describe, trend,
compare periods, segment, retention, correlate, drivers, anomalies, A/B test).
Fixed rules choose one from your wording and your column names. **Code
computes every number**; a language model never writes one. Only when the rules
are unsure may a model pick between the analyses your wording already points
at (a question that points at none is refused), and only a model
you run yourself (a local model) is asked: it sees your question and the column
names and types, never your rows, and with a hosted model it is not asked at
all, so the rules decide or ask you.

Limits to know: one question per run (two questions in one are refused; ask the
next separately); a question that does not match one of the ten analyses is
refused and says so; very large files are analysed on a sample and marked as
such, and files too large for that are refused; a run that takes more than a
minute is stopped and says so. On a sampled file a total (a sum per month, say)
is scaled up from the sample and the report calls it an estimate; a sampled
trend of totals leaves out the typical period-to-period move, which would mostly
measure the sampling. Ask for an *average* or *mean* per period and you get one,
not a total. Reports are stored per user in the same object storage as your
uploads (a single-process development install without object storage keeps them
in a local directory). Sharing and payment are not part of this release. The
rules can pick the wrong analysis for a loosely worded question; naming the
column and what to do with it helps, and the report says which analysis ran.

### Sampled or complete?

For speed, Avaloka explores on a sample. When you need an exact figure, say so:

> "How many distinct aisles are there?"        *— fast, sampled*
> "Now compute that on the entire dataset."    *— exact, full scan*

**Avaloka always tells you which it used.** This matters: a sampled
distinct-count is an estimate, and treating it as exact is how a confident wrong
answer happens.

---

## 5. Visualization

Avaloka creates charts for you automatically. Whenever you upload a dataset or
run an analysis, the **Auto Insights** panel fills with **up to five charts**
chosen to explain the data in front of you. You do not have to ask, or pick
chart types. Fewer than five is normal — a narrow dataset simply has less worth
charting.

> **[Screenshot placeholder — `auto-insights-panel.png`]**
> *Auto Insights with automatically generated charts.*

Every prompt that produces a result dataset also refreshes the charts. Asking a
chart-shaped question steers what gets visualized:

> "Plot monthly revenue by region."
> "Chart trips by hour of day."
> "Scatter fare vs distance."
> "Compare holiday vs non-holiday sales visually."

Charts are interactive — hover for values, click the expand icon for fullscreen.

> **[Screenshot placeholder — `chart-expanded.png`]**
> *A chart opened fullscreen.*

| Chart | Best for |
| --- | --- |
| **Bar** | Comparing categories, such as sales per region |
| **Line** | Change over time or another ordered axis |
| **Pie** | How a whole splits into parts, for a small number of categories |
| **Scatter** | The relationship between two numeric columns |
| **Histogram** | The distribution of one numeric column |

Those five are the whole set. Asking for a chart type outside it — a heatmap,
say — will get you something else rather than an error, so if the shape matters,
ask for one of the five.

---

---

## 6. Large files and connections

A connection stores the address and sign-in details for one place your data
lives — a database or a cloud storage bucket. You create it once and refer to it
afterwards by the name you gave it. Connections are created in the **Data
Sources** panel (the **Database** page in the left rail).

> Connections to external databases and clouds are listed as a **paid
> capability** in [EDITIONS.md](EDITIONS.md). File upload and analysis are
> available in every edition. Cloud connections also need the workspace
> database (Supabase) that a hosted or Helm install has; the single-user Docker
> quickstart does not, and says so when you try.

### Files over 100 MB

Upload takes files up to 100 MB. Larger data stays where it is and Avaloka
reads it from there:

1. Put the file in a bucket — Google Cloud Storage, AWS S3, Azure Blob, or an
   S3-compatible store you run such as **SeaweedFS** or **MinIO**.
2. Create a cloud connection to it (below).
3. Register or browse the file from the connection. Big files run as background
   jobs on the compute cluster, and you are notified when the analysis is ready.

Reading from a connection is not limited to 100 MB.

### Connecting to cloud storage

On the **Database** page, open the **Cloud** tab and click **New Connection**.
Choose **Amazon S3**, **Azure Blob Storage** or **Google Cloud Storage**.

| Field | What to enter |
| --- | --- |
| Connection Name | A name you will recognise |
| Region | The bucket's region (S3) |
| Custom Endpoint URL | Leave empty for real AWS. For SeaweedFS or MinIO, the address of its S3 API |
| Access Key / Secret Key | The store's keys (Google Cloud Storage: project ID and service-account JSON) |
| Bucket or Container name | Where your data is |

After **Test & Save Connection**, your connections are listed with actions: the
folder icon browses datasets inside the connection, the pen icon updates the
details. Your keys are stored encrypted.

### Using SeaweedFS or MinIO

SeaweedFS and MinIO speak the S3 protocol, so you connect them **as AWS S3**
and set **Custom Endpoint URL** to the address Avaloka can reach them at. The
same endpoint is used when you browse the bucket, when an analysis runs on the
API server, and when a job runs on the Ray cluster, so the cluster must be able
to reach that address too — an address that works from your laptop's browser may
not work from inside a Kubernetes cluster.

The Kubernetes install ships its own SeaweedFS store, used for uploaded files,
model artifacts and Ray work. You can point a connection at it like any other
S3 store; its address inside the cluster and its keys are in the chart values
(`seaweedfs.*`). The single-user Docker quickstart has no object store and no
cloud connections.

### Connecting to a database

In **Data Sources**, expand **SQL Datastore** → **Connections** → **New
Connection**.

| Field | What to enter |
| --- | --- |
| Connection Name * | A name for this connection, e.g. `Production Database` |
| Customer ID * | A short identifier — letters, numbers and underscores only |
| Customer Name * | Your organisation's full name |
| Contact Email * | A contact address for this connection |
| Connection Type * | The purpose of this database, e.g. `production` |
| Database Type * | Select from the dropdown |
| Host * | The server address, e.g. `db.example.com` |
| Port | The port number, e.g. `5432` |
| Database Name * | The database to connect to |
| Username * | The sign-in username |
| Password * | The sign-in password |
| Query Timeout (seconds) | How long a query may run before stopping |
| Max Rows | The maximum rows a query returns |

Fields marked `*` are required. Click **Test & Register** — Avaloka tests the
connection before saving, so an incorrect detail is reported immediately rather
than during a later transfer.

### Partitioned tables

A folder of Parquet files split into partitions (for example one folder per
year) can be registered as **one dataset** (the `register-existing-folder` call
in the [API reference](api.md)). Avaloka reads the whole table, and a folder
name such as `year=2024` becomes a column called `year`. Large folders run on
the cluster, which analyses the first rows in file order and says that the
result is a sample.

---

## 7. Your dataset catalog

Avaloka keeps a catalog of every dataset an analysis touches — your uploads,
tables you read through a connection, and the outputs of analyses — with its
columns and a version. A new version is recorded only when the data's shape or
its source's version changes, and each analysis remembers the version it used.

**In chat**, ask for what you have, or bring one back by name:

> "List my datasets."
> "Use my.sales_2024."
> "What did we find about fraud rates in earlier analyses?"

A dataset is referred to as `my.<name>`, `my.<name>@<version>` or
`analysis:<id>`. If Avaloka no longer holds a copy, it says so rather than
guessing.

**On the command line**:

```bash
avaloka catalog list
avaloka catalog show my.sales_2024
avaloka catalog use my.sales_2024     # prints the command that runs on it
avaloka catalog forget my.sales_2024  # asks first; removes it and what hangs off it
```

The catalog is yours alone and is available in every edition. There is no
catalog page in the web app yet; the Datasets and File History lists in the
workspace draw on it. A catalog shared across a team is an Enterprise feature
that is not available in this build yet.

---

## 8. The swarm

A **swarm mission** is Avaloka cloning herself. Each clone takes a shard of your
data and runs the same analysis on it; the original then converges what they
bring back into one answer. It is how a big dataset gets a team's worth of
attention without you splitting it by hand.

### How many clones

The swarm is open in every edition, with one limit — how many clones a mission
may use:

| Edition | Clones per mission |
| --- | --- |
| Open source, Free | 2 |
| Professional | 16 |
| Enterprise | no cap |

Asking for more is not an error: Avaloka runs the most your edition allows and
tells you, for example *"Swarm limited to 2 clones on the free open-source
edition: you asked for 8, so 2 will run."* Clones run on the machine Avaloka
runs on, not on a cluster.

### Starting a mission

**From the Swarm page.** Open **Swarm** in the left rail.

1. Pick a **Dataset**. The list has the sample datasets and, under **Your
   uploads**, every file you have uploaded. Only you see your own uploads.
2. Write the **Goal** in plain words.
3. Choose **Kind**: *analyze*, or *train* (then name the **Target column** and,
   optionally, a **Metric**).
4. Set **Clones** and start.

The page shows each clone's card as it works, with tabs for the live view, each
clone's document, episodes and telemetry. Missions you started are listed on the
page.

**From chat.** On any analysis, ask for it: *"swarm this: which segments drive
churn?"* — or say "clone yourself", "send in the team" or "fan out". *"Check on
the swarm"* reports status. If the mission finishes while the chat is waiting, a second
message gives the merged findings; otherwise it keeps running after the chat
reply, so you can come back to it.

**From the command line.**

```bash
avaloka coordinate data.csv --goal "Which segments drive churn?" --swarm 2
```

It writes a trace, an executive report and a coordination summary under
`./avaloka-fleet`. `--debug` narrates every specialist step.

> A sample dataset is fine to try the swarm on. For your own file, start from
> the Swarm page's *Your uploads* list, or from the analysis the file belongs to.

---

## 9. Seeing how an answer was made

Every analysis records what its agents did. You do not have to trust the answer
— you can read the working.

**Open it.** On an analysis, click **Agent trace**. A panel opens with four
tabs, and **Open full page** shows the same thing at full size.

| Tab | What it shows |
| --- | --- |
| **Planner graph** | The plan drawn from the data operations it actually performed — not a list of step names |
| **Steps** | Every agent step: decisions, calculations, model calls, hand-offs |
| **Agents** | Per agent: time, tokens, outcomes |
| **Swarm** | If clones ran, one card per clone with its status, role and focus |

The header shows wall time, steps, model calls (and how many failed), tokens in
and out, and cost. A model with no price on file is counted as *unpriced*
rather than shown as free.

**Where the trace goes.** The full trace can contain your column names and
values, so it stays in your own deployment. What would be sent as telemetry is
metadata only, and the telemetry tab of a mission shows you exactly that.

**How long it is kept.** The last 25 turns of a conversation, for as long as the
session lasts (seven days by default). Deleting the conversation deletes its
trace.

---

## 10. When a run fails: recovery

Sometimes generated code runs fine on a sample and fails on your full data —
a column of numbers with a stray word in it, a date in two formats. In 2.0 a
failed run is not the end of the answer.

Avaloka's **Recovery** step diagnoses the error and does one of three things:

- **Repair the data.** It applies one fix from a short, fixed list — turn a
  column into numbers, parse a date column, fill missing values, or leave out
  bad rows — on a working copy for this turn. **Your original dataset is never
  changed.** The same analysis then runs again.
- **Fix the code.** The Coder is sent the error and the earlier code, and the
  fix has to pass the Validator again.
- **Stop**, and tell you plainly what it tried — when the problem is memory, a
  time limit, an unreadable file, or it has used up its attempts.

**Nothing is done silently.** Every repair is stated in the reply, one sentence
each. And when the missing values are in the very column a calculation measures,
Avaloka **asks you**:

> "40 of 1,000 rows have no value in `revenue`, the column this calculation
> measures. Should I fill them with the median, or leave them out?"

Answer in chat and it carries on. It also asks before doing anything large —
filling a column that is more than 10% missing, leaving out more than 5% of
your rows, or repairing more than five columns.

Recovery covers runs on your server and in the isolated executor. Runs on the
Ray cluster and scheduled runs are not covered; a scheduled run needs its
answer to the missing-values question set ahead of time by its administrator.
In the trace the step is called **Recovery**.

---

## 11. Data transfer

The **Data Transfer Agent (DTA)** moves data from one place to another — into a
database, into a cloud bucket, or into a different file format — and can clean
or reshape it on the way. You describe the transfer in chat; the agent writes
and runs it.

> "Transfer aisles.csv from the instacart-mba connection to the walmart connection under transfers/aisles_copy.csv."
> "Move my cleaned housing dataset to the nyc-taxi bucket connection."

> **[Screenshot placeholder — `dta-transfer-chat.png`]**
> *A transfer requested and confirmed in chat.*

### What it can read

| Source | Supported |
| --- | --- |
| Files | CSV, JSON, Parquet |
| Databases | MySQL, PostgreSQL |

CSV and Parquet can be read **directly from a cloud bucket**. JSON can only be
read after it has been loaded into Avaloka — if your JSON is in a bucket,
convert it to CSV or Parquet first.

### What it can write

| Destination | Supported |
| --- | --- |
| Files | CSV, TSV, JSON, Parquet, Excel (`.xlsx`), XML, Avro, ORC |
| Databases | MySQL, PostgreSQL |

All eight file formats are available when writing to a cloud bucket.

> **Read and write are not symmetric.** Avaloka writes eight file formats but
> reads three. If you need to transfer *from* a format not in the read list,
> load it into Avaloka first, then transfer.

### Databases you can query but not transfer into

You can register and query **SQLite, SQL Server, Oracle, MariaDB, and
MongoDB** in addition to MySQL and PostgreSQL. Transfers currently target
**MySQL and PostgreSQL** only. If you are planning a migration, plan it around
the transfer list, not the query list.

---

---

## 12. Model training and inference

The **Model Training Agent (MTA)** turns a dataset into a model you can test in
chat. Tell it what to predict, review its choices, approve training, then ask
for predictions.

### Worked example

**Dataset:** `housing.csv` (California Housing Prices)
**Target:** `median_house_value` · **Task:** regression

**1. Upload the dataset.** Confirm `median_house_value` appears as a column
before requesting training.

**2. Ask for training in one direct request:**

> "Train a regression model to predict median_house_value using longitude, latitude, housing_median_age, total_rooms, total_bedrooms, population, households, median_income, and ocean_proximity."

**3. Review the plan.** It shows the model type, target, selected features,
epochs, optimizer, learning rate, and batch size. **Training has not started
yet.**

> **[Screenshot placeholder — `mta-training-plan.png`]**
> *The training plan shown for review.*

**4. Change or expand it.** Ask *"Show the full detailed training plan"* for
everything, or amend it conversationally — *"Add SibSp as a feature too"*,
*"Change it to 5 epochs"*.

**5. Approve:**

> "Looks good — go ahead and train it."

> **[Screenshot placeholder — `mta-training-progress.png`]**
> *Training in progress.*

**6. Predict.** Provide example values in chat, or use the **Inference Panel**.

> **[Screenshot placeholder — `inference-panel.png`]**
> *The Inference Panel with a prediction returned.*

Before training begins, Avaloka screens the data for **leakage** — a feature
that gives away the answer. If it finds any, training is blocked and the finding
explained. A leaking model reports excellent scores and fails in production, so
this is a refusal worth having.

Every result is compared against a **trivial baseline**. If a model does not
beat it, Avaloka says so plainly — that is a real finding, not a failure.

---

---

## 13. Memory, privacy and local models

### Context Memory

Context Memory lets Avaloka remember your data, preferences and past results
while you work, so each prompt builds on what came before. It works
automatically, and you can also tell it explicitly what to remember.

**What Avaloka remembers:**

- **Your dataset** — its columns and layout, so you do not re-describe it every prompt.
- **Your working style** — built up quietly as you work; for example, that you prefer medians, or always exclude null rows.
- **Things you ask it to remember** — any preference or fact you state explicitly. These are **protected**: newer memories never crowd them out.
- **Your past results** — charts, tables and model results it can reuse instead of redoing the work.

> "Preference: always include row counts in any table you show me."
> "Use the cleaned dataset from before."
> "What did we find about fraud rates in earlier analyses?"

**Memory is scoped in 2.0.** What a conversation teaches Avaloka stays in that
conversation. Only general preferences (answer style, units, number and chart
formats) follow you to your other conversations, and facts about a dataset stay
with that dataset. Deleting a conversation deletes what it learned. In 1.x a
fresh conversation could pick up another conversation's instruction; that no
longer happens.

If you are upgrading from 1.x, learned memory starts empty: what 1.x stored is
not read again, and preferences are learned afresh as you work.

**Where it is stored.** Remembered schemas live in Redis and style signatures in
Chroma. Recalling similar past insights by vector search (Layer 4) is **off by
default**: an administrator turns it on with `MEMORY_L4_BACKEND=pgvector`, which
keeps it in a PostgreSQL database with the `vector` extension. With it off,
Avaloka still remembers your schemas, preferences and style; it just does not
look up older insights. (Milvus, used by earlier builds, is gone.)

### Private by default

- **Embeddings are computed on your machine** with a bundled model. Memory text
  goes to OpenAI only if an administrator sets `EMBEDDING_PROVIDER=openai` and a
  dedicated key; a chat key alone never sends it.
- **Generated code runs in a separate executor** with no route to your
  databases or the internet, no secrets in its environment, a non-root user and
  a read-only filesystem. This covers the Docker quickstart and the Kubernetes
  chart's analysis path. It does **not** yet cover jobs sent to the Ray
  cluster, the data-transfer runner, or the SSH execution path, so on a
  deployment that uses those, generated code has the reach it had in 1.x.
- **Telemetry is metadata only.** It carries no column names, values or outputs.
- **A hosted model does receive some of your data.** With the default provider,
  or any other hosted one, the model provider is sent your question and the
  context needed to answer it: file names, column names, sample rows, and output
  from your runs (error text and result tables, which stay in the conversation
  history). A result table can hold many of your rows. With a local model, no
  model request leaves your environment.

### Local models

You can run Avaloka on a model on your own hardware, with no cloud model at all.
Without any configuration the default provider is OpenRouter; a local model is
something an administrator turns on:

- **Docker quickstart** — runs against Ollama on your machine, and its model is
  Granite: `ollama pull granite4:3b` (2.1 GB). Set `INFERENCE_LOCAL_MODEL` in
  `.env.quickstart` to use another.
- **Kubernetes** — `--set inference.provider=local --set localLLM.enabled=true`.
- **The default local model is IBM Granite 4.0 3B** (`granite4:3b`, Apache-2.0,
  about 2 GB on disk and 5 GB in memory). A larger option, `gpt-oss:20b`, is
  better at hard questions and needs about 13 GB.

A model you run yourself **never gets a cloud backup**: if it fails, Avaloka
says so rather than quietly sending your data to a cloud model. Expect a small
local model to be weaker than a large hosted one on hard analyses; Granite's
quality was measured on an Apple-silicon Mac only.

---

## 14. Scheduling

Append *when to run* to any prompt and Avaloka creates a scheduled job:

> "Every Monday 9am, recompute the fraud rate by ProductCD and store the result."

> **[Screenshot placeholder — `scheduler-task-created.png`]**
> *A scheduled job created from a prompt.*

For a repeating task, say how often to run it and how many times to repeat. Any
phrasing of the schedule works.

Ask for your tasks in chat at any time:

> "List my scheduled tasks."

> **[Screenshot placeholder — `scheduler-task-list.png`]**
> *The task list returned in chat.*

When a job finishes, its status message updates. If the job modified a dataset,
the output view refreshes automatically.

Model training, data transfers, distributed execution, and inference-service
startup all schedule their own jobs when requested through chat.

---

---

## 15. FAQ and troubleshooting

| What you see | What to do |
| --- | --- |
| No sign-in link arrived | Check spam. The likeliest cause is a different address from the one your invitation went to |
| "Your account has been deactivated" | Contact your organisation administrator; re-sending the link will not help |
| Looking for a password field | Hosted workspaces have none — sign-in is by emailed link. A single-user quickstart install does have one; `scripts/quickstart.sh password` prints it |
| A capability is refused | It may be gated by your edition — see [EDITIONS.md](EDITIONS.md) |
| Two answers give different numbers | One was sampled, one was complete. Ask "on the entire dataset" for the authoritative figure |
| Training will not start | The integrity screen found leakage. Read the finding — a leaking feature usually should be dropped |
| A model reports poor results | It did not beat the baseline. The signal may not be in the data |
| A transfer will not read my file | Check the read formats in chapter 11 — reads are narrower than writes |
| Upload rejected as too large | 100 MB per file. Connect your storage and read the file from there (chapter 6). On a hosted plan also 10 files and 200 MB per upload |
| The swarm ran fewer clones than I asked | Your edition's cap — chapter 8 |
| The answer says it filled or left out some rows | That was Recovery; the reply lists each repair, and your original data is untouched — chapter 10 |
| Cloud connection says it needs Supabase | The single-user quickstart has no workspace database; use a hosted or Kubernetes install |
| A Ray job cannot reach my SeaweedFS or MinIO | The endpoint must be reachable from the cluster, not only from your browser |
| Charts look nothing like what I asked for | Only bar, line, pie, scatter and histogram are produced — chapter 5 |
| The **Ask** page refuses my question | It matches none of the ten analyses, holds two questions, or the file lacks what the analysis needs (a date column, a number to measure). The refusal says which; rephrase with a column name and one thing to do with it |

Always log out on shared devices — signing out clears the stored session along
with local and session storage.

---

## Where to go next

| | |
| --- | --- |
| Every capability, format, endpoint and edition gate | [Technical User Guide](TECHNICAL_USER_GUIDE.md) |
| Installing and licensing | [INSTALL.md](INSTALL.md) · [EDITIONS.md](EDITIONS.md) |
| Calling Avaloka from code | [api.md](api.md) · [cli.md](cli.md) · [CLI User Guide](cli-user-guide.html) |
| Running it on Kubernetes | [deployment.md](deployment.md) |
| What changed, release by release | [CHANGELOG.md](../CHANGELOG.md) · [releases/2.0.md](releases/2.0.md) |

---

*Avaloka is open source under the Apache License 2.0.*
