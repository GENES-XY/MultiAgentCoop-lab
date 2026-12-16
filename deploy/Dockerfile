FROM python:3.12-slim
WORKDIR /opt/coop
RUN python -m pip install --no-cache-dir --only-binary=:all: PyYAML==6.0.3
COPY cli_handoff/ cli_handoff/
COPY coop_lab/ coop_lab/
COPY coop_search/ coop_search/
COPY pilot/ pilot/
COPY research_pilots/ research_pilots/
COPY rts_lab/ rts_lab/
USER 65532:65532
ENTRYPOINT ["python","-B","-X","utf8","-m","coop_lab.hub.sandbox"]
