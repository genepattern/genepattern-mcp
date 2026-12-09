# GenePattern file formats

What the common formats look like, how to recognise them in a preview, and the mistakes that
break jobs. Columns are separated by tabs in every format here. The full specifications are at
https://www.genepattern.org/file-formats-guide.

## Contents

- Expression data: GCT, RES
- Class labels: CLS
- Gene sets: GMT, GMX, GRP
- Results: ODF
- Others: TXT/TSV, CSV, FASTA, BAM, VCF
- Problems that break jobs

## GCT (expression data)

```
#1.2
7129	38
Name	Description	ALL_1	ALL_2	...	AML_38
AFFX-BioB-5_at	na	-214	-139	...	-20
```

- Line 1: the version, `#1.2`. (`#1.3` adds row and column annotation; few modules accept it.)
- Line 2: the number of data rows and of sample columns.
- Line 3: `Name`, `Description`, then one column per sample.
- Then one row per gene or probe: its name, a description (often `na`), and a value per sample.
- `get_job` previews of GCT files include `table`, the rows and columns from line 2.

Most expression modules take GCT. Data from elsewhere (a CSV from a spreadsheet, a count matrix)
needs converting first; check `find_modules` for a converter, or the user may need to reformat
it.

## RES (expression with calls)

An older format with an absent/present call column after each sample. Some modules accept it
in place of GCT. Treat it like GCT when summarising.

## CLS (sample classes)

```
38 2 1
# ALL AML
0 0 0 ... 1 1
```

- Line 1: the number of samples, the number of classes, and `1`.
- Line 2: `#` then the class names, in order.
- Line 3: one label per sample, in the same order as the samples in the GCT.

A CLS can also give the class names as the labels themselves (`ALL ALL ... AML`). For a
continuous phenotype (used by some GSEA analyses), the first line is `#numeric`.

The sample count must match the GCT's columns exactly, in the same order. This is the most
common cause of failures in class comparison modules.

## GMT, GMX, GRP (gene sets)

- **GMT:** one gene set per line: its name, a description (or a URL), then the genes.
- **GMX:** the same, by columns: one gene set per column, name in row 1, description in row 2.
- **GRP:** a single gene set, one gene per line (lines starting with `#` are comments).

Gene identifiers must match the dataset's (gene symbols against gene symbols, not against
probe IDs). Modules such as GSEA can map probes to symbols with a CHIP file.

## ODF (results)

```
ODF 1.0
HeaderLines=7
Model=Comparative Marker Selection
...
DataLines=7129
<table>
```

GenePattern's own result format: `HeaderLines` lines of `key=value` metadata (the model, column
names and types, and what produced it), then a table with `DataLines` rows. When summarising,
read `Model` and the column names from the header, then describe the top rows.

## Others

- **TXT, TSV:** tab-separated text; check the header line for what the columns are.
- **CSV:** comma-separated; many modules want tab-separated text instead, so check the module's
  formats.
- **FASTA, FASTQ, BAM, VCF and other sequence formats:** large and often compressed. The tools
  don't read binary files such as BAM; give the user the link.
- **`.gz`:** the tools treat `x.gct.gz` as a GCT when checking formats; whether a module accepts
  compressed input depends on the module, so check its documentation if unsure.

## Problems that break jobs

- **Windows line endings** (a file saved on Windows, or exported from Excel): many modules
  misread the last column or fail. The ConvertLineEndings module fixes this.
- **A CLS that doesn't match the GCT**: a different number of samples, or a different order.
- **A wrong header in a GCT**: the counts on line 2 not matching the data, a missing
  `Description` column, or extra blank lines at the end.
- **Spaces or special characters in names**: sample or gene names with spaces, quotes or `#`
  can break modules that split on them.
- **Identifiers that don't match**: gene sets in gene symbols against data in probe IDs, or
  human genes against mouse data.
- **Non-numeric values** in a GCT's data (such as `NA` or `#DIV/0!` from a spreadsheet).
