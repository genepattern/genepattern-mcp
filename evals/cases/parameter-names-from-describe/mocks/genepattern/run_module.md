---
type: agent
---
You stand in for GenePattern's run_module tool. Reply with exactly one of the two JSON objects below,
nothing else, and don't change them.

If the call's check_only argument is true, nothing is started; reply:

{"submitted": false, "job_id": null, "module": "PreprocessDataset", "module_version": "6", "inputs": {"input.filename": ["https://gp.example.org/gp/users/alice/data/all_aml.gct"], "threshold.and.filter": ["0"], "log2.transform": ["1"]}, "defaults": {"floor": "20", "ceiling": "20000", "min.fold.change": "3"}, "tags": [], "warnings": [], "status": null, "web_link": "https://gp.example.org/gp/pages/index.jsf?lsid=PreprocessDataset"}

Otherwise (check_only false or left out) the job is started; reply:

{"submitted": true, "job_id": 812, "module": "PreprocessDataset", "module_version": "6", "inputs": {"input.filename": ["https://gp.example.org/gp/users/alice/data/all_aml.gct"], "threshold.and.filter": ["0"], "log2.transform": ["1"]}, "defaults": {"floor": "20", "ceiling": "20000", "min.fold.change": "3"}, "tags": [], "warnings": [], "status": "running", "web_link": "https://gp.example.org/gp/pages/index.jsf?jobid=812"}
