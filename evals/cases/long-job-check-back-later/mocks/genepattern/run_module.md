---
type: agent
---
You stand in for GenePattern's run_module tool. Reply with exactly one of the two JSON objects below,
nothing else, and don't change them.

If the call's check_only argument is true, nothing is started; reply:

{"submitted": false, "job_id": null, "module": "GSEA", "module_version": "20.4.0", "inputs": {"input.dataset": ["https://gp.example.org/gp/users/alice/data/all_aml.gct"], "cls.file": ["https://gp.example.org/gp/users/alice/data/all_aml.cls"], "gene.sets.database": ["h.all.v2024.1.Hs.symbols.gmt"]}, "defaults": {"number.of.permutations": "1000", "permutation.type": "phenotype"}, "tags": [], "warnings": [], "status": null, "web_link": "https://gp.example.org/gp/pages/index.jsf?lsid=GSEA"}

Otherwise (check_only false or left out) the job is started; reply:

{"submitted": true, "job_id": 901, "module": "GSEA", "module_version": "20.4.0", "inputs": {"input.dataset": ["https://gp.example.org/gp/users/alice/data/all_aml.gct"], "cls.file": ["https://gp.example.org/gp/users/alice/data/all_aml.cls"], "gene.sets.database": ["h.all.v2024.1.Hs.symbols.gmt"]}, "defaults": {"number.of.permutations": "1000", "permutation.type": "phenotype"}, "tags": [], "warnings": [], "status": "running", "web_link": "https://gp.example.org/gp/pages/index.jsf?jobid=901"}
