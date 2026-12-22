# =============================================================================
# NGINX DOCKERFILE - Production Image with Certbot
# Hotspot Platform - Reverse Proxy
# =============================================================================

FROM nginx:alpine

# Install certbot and utilities
RUN apk add --no-cache \
    certbot \
    certbot-nginx \
    curl \
    bash \
    openssl

# Create directories
RUN mkdir -p /var/www/certbot \
    /etc/letsencrypt \
    /var/log/nginx \
    /etc/nginx/conf.d \
    /etc/nginx/snippets

# Copy nginx configuration
COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY nginx/conf.d/ /etc/nginx/conf.d/

# Copy entrypoint scripts
COPY scripts/certbot-entrypoint.sh /usr/local/bin/certbot-entrypoint.sh
COPY scripts/certbot-renew.sh /usr/local/bin/certbot-renew.sh
RUN chmod +x /usr/local/bin/certbot-entrypoint.sh /usr/local/bin/certbot-renew.sh

# Create nginx user with specific UID/GID for file permissions
RUN addgroup -g 101 -S nginx 2>/dev/null || true && \
    adduser -S -D -H -u 101 -h /var/cache/nginx -s /sbin/nologin -G nginx nginx 2>/dev/null || true

# Set permissions
RUN chown -R nginx:nginx /var/www/certbot \
    /etc/letsencrypt \
    /var/log/nginx

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD curl -f http://localhost/health || exit 1

# Expose ports
EXPOSE 80 443

# Start script
COPY scripts/entrypoint-nginx.sh /docker-entrypoint.d/30-nginx-config.sh
RUN chmod +x /docker-entrypoint.d/30-nginx-config.sh

CMD ["nginx", "-g", "daemon off;"]