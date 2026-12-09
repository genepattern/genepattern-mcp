FROM python:3.12-slim

# genepattern-mcp 2.0 runs over stdio: run with `docker run -i --rm -e GENEPATTERN_KEY ... IMAGE
#   --genepattern https://YOUR.GENEPATTERN.SERVER/gp`. (The HTTP server for GenePattern Copilot is on the 1.x branch.)
COPY . /srv/genepattern-mcp/
WORKDIR /srv/genepattern-mcp
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir --no-deps .

ENTRYPOINT ["genepattern-mcp", "serve"]
