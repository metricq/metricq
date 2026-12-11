FROM python:3.13-slim-trixie

RUN pip install --no-cache-dir snmpsim-lextudio

COPY data/ /data/

# metricq-source-snmp always asks port 161/udp, so the agent has to listen there.
# snmpsim binds the port as root and then refuses to keep running as root: it drops to
# nobody, whose index cache therefore has to be writable.
RUN mkdir -p /tmp/snmpsim-cache && chmod 1777 /tmp/snmpsim-cache

ENTRYPOINT ["snmpsim-command-responder", \
            "--data-dir=/data", \
            "--cache-dir=/tmp/snmpsim-cache", \
            "--process-user=nobody", "--process-group=nogroup", \
            "--agent-udpv4-endpoint=0.0.0.0:161", \
            "--logging-method=stderr:INFO"]
