# Pipelines and batch jobs

## Pipelines

A pipeline is a saved series of modules, where later steps use earlier steps' outputs. It runs
as one job (the parent) with a child job per step.

- `describe_module` on a pipeline lists its steps and whether each module is installed. A
  pipeline with a missing step can't run; `run_module` refuses it. Tell the user which modules
  are missing; installing modules is for the server's administrator.
- A pipeline's own parameters are usually a few of its steps' parameters, which the pipeline's
  author chose to expose. Everything else is fixed in the pipeline.
- `get_job` on the parent lists the child jobs with their status. The outputs are in the child
  jobs, so look at the steps that matter with `get_job` on their IDs.
- If a step fails, the later steps don't run. Read the failed child's `stderr_tail`, not the
  parent's.

## Doing it step by step instead

When there's no pipeline for what the user wants, run the modules one after another, passing
each result on as `job:<job id>/<file name>`. Wait for each job to finish (or check back later),
check its output, then show the user the next step's inputs before starting it. Tag the jobs
with the same tag so they can be found together with `list_jobs`.

## Batch jobs

A batch runs one module once per input file. Batches are started from the web UI; through the
tools, each `run_module` call starts one job. A batch appears as a parent job whose children
are the individual runs: summarise how many finished and failed, and look into the failures
with `get_job` on each failed child.
