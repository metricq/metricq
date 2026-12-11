FROM debian:bookworm-slim

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends openipmi \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/ipmi_sim /etc/ipmi

COPY lan.conf /etc/ipmi/lan.conf
COPY fake-ipmi.emu /etc/ipmi/fake-ipmi.emu
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 623/udp
ENTRYPOINT ["/entrypoint.sh"]
