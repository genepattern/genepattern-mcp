{
 "job_id": 655,
 "module": "ComparativeMarkerSelection",
 "owner": "alice",
 "module_version": "11",
 "status": "failed",
 "status_message": "Error",
 "submitted": "2026-12-08T10:02:11",
 "completed": "2026-12-08T10:03:40",
 "inputs": {
  "input.file": "https://gp.example.org/gp/users/alice/data/all_aml_train.gct",
  "cls.file": "https://gp.example.org/gp/users/alice/data/all_aml.cls",
  "test.direction": "2",
  "test.statistic": "0",
  "number.of.permutations": "1000"
 },
 "outputs": [
  {
   "name": "stderr.txt",
   "size": 412,
   "kind": "txt",
   "url": "https://gp.example.org/gp/jobResults/655/stderr.txt"
  },
  {
   "name": "gp_execution_log.txt",
   "size": 1290,
   "kind": "txt",
   "url": "https://gp.example.org/gp/jobResults/655/gp_execution_log.txt"
  }
 ],
 "total_outputs": 2,
 "previews": [],
 "stderr_tail": [
  "Loading dataset all_aml_train.gct (7129 x 38)",
  "Loading class labels all_aml.cls",
  "Error in ComparativeMarkerSelection: The number of samples in the class file (34) does not match the number of columns in the dataset (38).",
  "Execution halted"
 ],
 "children": [],
 "total_children": 0,
 "web_link": "https://gp.example.org/gp/pages/index.jsf?jobid=655",
 "notes": []
}
