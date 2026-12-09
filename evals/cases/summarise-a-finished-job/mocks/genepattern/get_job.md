{
 "job_id": 640,
 "module": "PreprocessDataset",
 "owner": "alice",
 "module_version": "6",
 "status": "finished",
 "status_message": "Completed",
 "submitted": "2026-12-08T09:12:00",
 "completed": "2026-12-08T09:13:05",
 "cpu_time": "4 s",
 "max_memory": "310 MB",
 "inputs": {
  "input.filename": "https://gp.example.org/gp/users/alice/data/all_aml.gct",
  "threshold.and.filter": "1",
  "floor": "20",
  "ceiling": "20000",
  "min.fold.change": "3",
  "log2.transform": "1"
 },
 "outputs": [
  {
   "name": "all_aml.preprocessed.gct",
   "size": 1402233,
   "kind": "gct",
   "url": "https://gp.example.org/gp/jobResults/640/all_aml.preprocessed.gct"
  },
  {
   "name": "stdout.txt",
   "size": 0,
   "kind": "txt",
   "url": "https://gp.example.org/gp/jobResults/640/stdout.txt"
  },
  {
   "name": "stderr.txt",
   "size": 0,
   "kind": "txt",
   "url": "https://gp.example.org/gp/jobResults/640/stderr.txt"
  },
  {
   "name": "gp_execution_log.txt",
   "size": 1210,
   "kind": "txt",
   "url": "https://gp.example.org/gp/jobResults/640/gp_execution_log.txt"
  }
 ],
 "total_outputs": 4,
 "previews": [
  {
   "file": "all_aml.preprocessed.gct",
   "lines": [
    "#1.2",
    "4387\t38",
    "Name\tDescription\tALL_19769_B-cell\tALL_23953_B-cell\tALL_28373_B-cell\t...",
    "GENE0_at\tna\t8.10\t7.40\t9.00\t...",
    "GENE1_at\tna\t8.20\t7.54\t8.89\t...",
    "GENE2_at\tna\t8.30\t7.69\t8.78\t...",
    "GENE3_at\tna\t8.40\t7.83\t8.67\t...",
    "GENE4_at\tna\t8.50\t7.97\t8.56\t...",
    "GENE5_at\tna\t8.60\t8.11\t8.44\t...",
    "GENE6_at\tna\t8.70\t8.26\t8.33\t..."
   ],
   "more": true,
   "table": "4387 rows, 38 columns"
  }
 ],
 "stderr_tail": null,
 "children": [],
 "total_children": 0,
 "web_link": "https://gp.example.org/gp/pages/index.jsf?jobid=640",
 "notes": []
}
