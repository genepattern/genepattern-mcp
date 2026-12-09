{
 "name": "PreprocessDataset",
 "version": "6",
 "lsid": "urn:lsid:broad.mit.edu:cancer.software.genepattern.module.analysis:00020:6",
 "description": "Performs several preprocessing steps on a res, gct, or odf input file",
 "type": "Preprocess & Utilities",
 "categories": [
  "Preprocess & Utilities"
 ],
 "output_formats": [
  "gct",
  "res"
 ],
 "parameters": [
  {
   "name": "input.filename",
   "description": "input data file",
   "required": true,
   "default": null,
   "type": "file",
   "file_formats": [
    "gct",
    "res",
    "odf"
   ],
   "multiple": false
  },
  {
   "name": "threshold.and.filter",
   "description": "apply floor, ceiling and variation filter",
   "required": true,
   "default": "1",
   "type": "text",
   "file_formats": [],
   "multiple": false,
   "choices": [
    {
     "value": "0",
     "label": "no"
    },
    {
     "value": "1",
     "label": "yes"
    }
   ],
   "choices_fixed": true,
   "more_choices": 0
  },
  {
   "name": "floor",
   "description": "value for floor threshold",
   "required": true,
   "default": "20",
   "type": "integer",
   "file_formats": [],
   "multiple": false
  },
  {
   "name": "ceiling",
   "description": "value for ceiling threshold",
   "required": true,
   "default": "20000",
   "type": "integer",
   "file_formats": [],
   "multiple": false
  },
  {
   "name": "min.fold.change",
   "description": "minimum fold change for filter",
   "required": true,
   "default": "3",
   "type": "number",
   "file_formats": [],
   "multiple": false
  },
  {
   "name": "log2.transform",
   "description": "apply log2 transform after all other preprocessing steps",
   "required": true,
   "default": "0",
   "type": "text",
   "file_formats": [],
   "multiple": false,
   "choices": [
    {
     "value": "0",
     "label": "no"
    },
    {
     "value": "1",
     "label": "yes"
    }
   ],
   "choices_fixed": true,
   "more_choices": 0
  },
  {
   "name": "output.file",
   "description": "output file name",
   "required": true,
   "default": "<input.filename_basename>.preprocessed",
   "type": "text",
   "file_formats": [],
   "multiple": false
  }
 ],
 "job_options": [],
 "license_required": false,
 "web_link": "https://gp.example.org/gp/pages/index.jsf?lsid=PreprocessDataset",
 "notes": []
}
