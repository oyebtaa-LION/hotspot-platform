FROM alpine:3.20

RUN apk add --no-cache \
    freeradius \
    freeradius-postgresql \
    freeradius-eap \
    freeradius-utils \
    postgresql-client \
    openssl \
    bash

COPY docker-entrypoint.sh /usr/local/bin/hotspot-radius-entrypoint
COPY healthcheck-radius.sh /usr/local/bin/healthcheck-radius
COPY mods-config/ /etc/raddb/mods-config/
COPY radiusd.conf /etc/raddb/radiusd.conf
COPY mods-config/dictionary.local /tmp/dictionary.local
RUN cat /tmp/dictionary.local >> /etc/raddb/dictionary

RUN chmod 0755 /usr/local/bin/hotspot-radius-entrypoint /usr/local/bin/healthcheck-radius

EXPOSE 1812/udp 1813/udp 3799/udp
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD /usr/local/bin/healthcheck-radius
ENTRYPOINT ["/usr/local/bin/hotspot-radius-entrypoint"]
CMD ["/usr/sbin/radiusd", "-f"]