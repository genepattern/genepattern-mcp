{
 "name": "GSEA",
 "version": "20.4.0",
 "lsid": "urn:lsid:broad.mit.edu:cancer.software.genepattern.module.analysis:00072:20.4.0",
 "description": "Gene Set Enrichment Analysis",
 "type": "Gene List Selection",
 "categories": [
  "Pathway Analysis"
 ],
 "output_formats": [],
 "parameters": [
  {
   "name": "input.dataset",
   "description": "expression dataset",
   "required": true,
   "default": null,
   "type": "file",
   "file_formats": [
    "gct",
    "res",
    "txt"
   ],
   "multiple": false
  },
  {
   "name": "cls.file",
   "description": "phenotype labels",
   "required": true,
   "default": null,
   "type": "file",
   "file_formats": [
    "cls"
   ],
   "multiple": false
  },
  {
   "name": "gene.sets.database",
   "description": "gene sets",
   "required": true,
   "default": null,
   "type": "file",
   "file_formats": [],
   "multiple": true,
   "choices": [
    {
     "value": "h.all.v2024.1.Hs.symbols.gmt",
     "label": "h.all.v2024.1.Hs.symbols.gmt [Hallmarks]"
    }
   ],
   "choices_fixed": false,
   "more_choices": 0
  },
  {
   "name": "number.of.permutations",
   "description": "number of permutations",
   "required": true,
   "default": "1000",
   "type": "integer",
   "file_formats": [],
   "multiple": false
  },
  {
   "name": "permutation.type",
   "description": "type of permutation",
   "required": true,
   "default": "phenotype",
   "type": "text",
   "file_formats": [],
   "multiple": false,
   "choices": [
    {
     "value": "phenotype"
    },
    {
     "value": "gene_set"
    }
   ],
   "choices_fixed": true,
   "more_choices": 0
  }
 ],
 "job_options": [],
 "license_required": false,
 "web_link": "https://gp.example.org/gp/pages/index.jsf?lsid=GSEA",
 "notes": []
}
