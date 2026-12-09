# Common GenePattern modules, by question

Which modules suit which questions. Servers differ in what they have installed and in which
versions, so treat these as names to look for with `find_modules`, and take every parameter
from `describe_module`, never from this page.

## Preparing data

| Need | Modules to look for |
|---|---|
| Fix Windows line endings | ConvertLineEndings |
| Filter, threshold, log-transform or normalise expression data | PreprocessDataset |
| Normalise RNA-seq counts before clustering or class comparison | PreprocessReadCounts |
| Make expression data from raw arrays | ExpressionFileCreator |
| Fill in missing values | ImputeMissingValues.KNN |
| Remove batch effects | ComBat |
| Convert or reshape files | search for "convert" or the format name (e.g. txt2odf) |

## Differential expression and markers

| Need | Modules to look for |
|---|---|
| Genes that differ between two classes of samples (arrays or normalised data) | ComparativeMarkerSelection, then ExtractComparativeMarkerResults for the top genes |
| Differential expression from RNA-seq counts | DESeq2 |

ComparativeMarkerSelection needs a GCT and a matching CLS. DESeq2 needs raw counts, not
normalised values.

## Gene set enrichment

| Need | Modules to look for |
|---|---|
| Whether gene sets are enriched between two phenotypes | GSEA |
| Enrichment for a ranked gene list (e.g. from a differential expression result) | GSEAPreranked |
| A per-sample enrichment score for each gene set | ssGSEAProjection |
| Look at the genes driving several enriched sets | GSEALeadingEdgeViewer (a viewer) |

GSEA takes an expression dataset, a CLS and gene sets. Gene sets are often chosen from a list
of MSigDB collections the module offers; check its choices with `describe_module`.

## Clustering and class discovery

| Need | Modules to look for |
|---|---|
| Hierarchical clustering of genes or samples | HierarchicalClustering |
| A fixed number of clusters | KMeansClustering |
| How stable clusters are, and how many there are | ConsensusClustering, NMFConsensus |

## Prediction

| Need | Modules to look for |
|---|---|
| Classify samples from a training set | SVM, KNN, CART, and their cross-validation versions |
| Match samples to templates | NearestTemplatePrediction |

## Viewers

Many modules in the "Visualizer" category (heat map, cluster and GSEA viewers) show results
interactively in the web UI and produce no files. Don't run them through the tools: give the
user the job's `web_link` and suggest the viewer to open there.

## Sequencing

Aligners and other sequencing modules (for example STAR.aligner) take large inputs and can run
for hours. Confirm the inputs carefully, start the job, report the job ID and check back later.
