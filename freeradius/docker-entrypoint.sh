#!/bin/sh
set -eu

RADD="/etc/raddb"
: "${POSTGRES_HOST:=127.0.0.1}"
: "${POSTGRES_PORT:=5433}"
: "${POSTGRES_DB:=hotspot}"
: "${POSTGRES_USER:=hotspot}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${RADIUS_SECRET:?RADIUS_SECRET is required}"

# Copy .orig module configs to their active names (Alpine freeradius packages them this way)
for f in "$RADD/mods-available"/*.orig; do
    [ -e "$f" ] && cp "$f" "${f%.orig}"
done

# Permit localhost health checks; NAS clients are maintained in clients.conf / SQL
# during router onboarding.
cat > "$RADD/clients.conf" <<EOF
client localhost {
    ipaddr = 127.0.0.1
    secret = ${RADIUS_SECRET}
    require_message_authenticator = no
}
client localhost_ipv6 {
    ipv6addr = ::1
    secret = ${RADIUS_SECRET}
}
EOF

# Create complete SQL module configuration based on base template
cat > "$RADD/mods-available/sql" <<EOF
sql sql {
    driver = "rlm_sql_postgresql"
    dialect = "postgresql"

    # Database connection
    server = "${POSTGRES_HOST}"
    port = ${POSTGRES_PORT}
    login = "${POSTGRES_USER}"
    password = "${POSTGRES_PASSWORD}"
    radius_db = "${POSTGRES_DB}"

    # Connection pooling
    pool {
        start = 5
        min = 5
        max = 32
        spare = 10
        uses = 0
        retry_delay = 30
        lifetime = 0
        idle_timeout = 60
    }

    # Query configuration
    query_file = "/etc/raddb/mods-config/sql/main/postgresql/queries.conf"

    # PostgreSQL-specific config
    postgresql {
        send_application_name = yes
    }

    # Accounting tables
    acct_table1 = "radacct"
    acct_table2 = "radacct"

    # Post-auth logging
    postauth_table = "radpostauth"

    # Auth tables
    authcheck_table = "radcheck"
    groupcheck_table = "radgroupcheck"
    authreply_table = "radreply"
    groupreply_table = "radgroupreply"
    usergroup_table = "radusergroup"

    read_groups = yes
    read_profiles = yes

    # Delete stale sessions
    delete_stale_sessions = yes

    # Safe characters
    safe_characters = "@abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_: /"

    # Dynamic clients (NAS devices loaded from SQL)
    read_clients = no
    client_table = "nas"

    # Multi-tenant: group attribute
    group_attribute = "SQL-Group"
}
EOF

ln -sf ../mods-available/sql "$RADD/mods-enabled/sql"

# CUI module not available in Alpine FreeRADIUS packages - disabled
# ln -sf ../mods-available/cui "$RADD/mods-enabled/cui"

# Create counter module configuration
cat > "$RADD/mods-available/counter" <<EOF
counter daily {
    filename = /var/log/freeradius/db.daily
    key = User-Name
    count_attribute = Acct-Session-Time
    reset = daily
    counter_name = Daily-Session-Time
    check_name = Max-Daily-Session
    reply_name = Session-Timeout
    allowed_service_type = Framed-User
    cache_size = 5000
}

counter weekly {
    filename = /var/log/freeradius/db.weekly
    key = User-Name
    count_attribute = Acct-Session-Time
    reset = weekly
    counter_name = Weekly-Session-Time
    check_name = Max-Weekly-Session
    reply_name = Session-Timeout
    allowed_service_type = Framed-User
    cache_size = 5000
}

counter monthly {
    filename = /var/log/freeradius/db.monthly
    key = User-Name
    count_attribute = Acct-Session-Time
    reset = monthly
    counter_name = Monthly-Session-Time
    check_name = Max-Monthly-Session
    reply_name = Session-Timeout
    allowed_service_type = Framed-User
    cache_size = 5000
}

counter forever {
    filename = /var/log/freeradius/db.forever
    key = User-Name
    count_attribute = Acct-Session-Time
    reset = never
    counter_name = Forever-Session-Time
    check_name = Max-Forever-Session
    reply_name = Session-Timeout
    allowed_service_type = Framed-User
    cache_size = 5000
}
EOF

ln -sf ../mods-available/counter "$RADD/mods-enabled/counter"

# Create sqlcounter module configuration
cat > "$RADD/mods-available/sqlcounter" <<EOF
sqlcounter dailycounter {
    sql_module_instance = sql
    dialect = postgresql
    counter_name = SQL-Daily-Session-Time
    check_name = SQL-Max-Daily-Session
    reply_name = Session-Timeout
    key = User-Name
    reset = daily
    query = "SELECT SUM(AcctSessionTime) FROM radacct WHERE UserName = '%{User-Name}'"
}

sqlcounter weeklycounter {
    sql_module_instance = sql
    dialect = postgresql
    counter_name = SQL-Weekly-Session-Time
    check_name = SQL-Max-Weekly-Session
    reply_name = Session-Timeout
    key = User-Name
    reset = weekly
    query = "SELECT SUM(AcctSessionTime) FROM radacct WHERE UserName = '%{User-Name}'"
}

sqlcounter monthlycounter {
    sql_module_instance = sql
    dialect = postgresql
    counter_name = SQL-Monthly-Session-Time
    check_name = SQL-Max-Monthly-Session
    reply_name = Session-Timeout
    key = User-Name
    reset = monthly
    query = "SELECT SUM(AcctSessionTime) FROM radacct WHERE UserName = '%{User-Name}'"
}

sqlcounter noresetcounter {
    sql_module_instance = sql
    dialect = postgresql
    counter_name = SQL-Max-All-Session-Time
    check_name = SQL-Max-All-Session
    key = User-Name
    reset = never
    query = "SELECT SUM(AcctSessionTime) FROM radacct WHERE UserName = '%{User-Name}'"
}

sqlcounter expire_on_login {
    sql_module_instance = sql
    dialect = postgresql
    counter_name = SQL-Expire-After-Initial-Login
    check_name = SQL-Expire-After
    key = User-Name
    reset = never
    query = "SELECT MIN(AcctStartTime) FROM radacct WHERE UserName = '%{User-Name}'"
}
EOF

ln -sf ../mods-available/sqlcounter "$RADD/mods-enabled/sqlcounter"

# Generate TLS certificates if they do not exist
CERT_DIR="$RADD/certs"
mkdir -p "$CERT_DIR"
if [ ! -f "$CERT_DIR/server.pem" ]; then
    echo "Generating self-signed TLS certificates for FreeRADIUS EAP..." >&2
    cd "$CERT_DIR"
    openssl genrsa -out ca.key 2048 2>/dev/null
    openssl req -new -x509 -key ca.key -out ca.pem -days 3650 -subj "/CN=FreeRADIUS-CA" 2>/dev/null
    openssl genrsa -out server.key 2048 2>/dev/null
    openssl req -new -key server.key -out server.csr -subj "/CN=freeradius.hotspot.local" 2>/dev/null
    openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -out server.crt -days 365 -sha256 2>/dev/null
    cat server.crt server.key > server.pem
    cp /etc/raddb/mods-config/dh "$CERT_DIR/dh" 2>/dev/null || true
    chmod 600 server.pem server.key ca.key
    chmod 644 ca.pem server.crt dh
    echo "TLS certificates generated." >&2
fi

# Create required directories
mkdir -p /var/log/freeradius/radacct
mkdir -p /var/log/freeradius
touch /var/log/freeradius/db.daily /var/log/freeradius/db.weekly /var/log/freeradius/db.monthly /var/log/freeradius/db.forever
touch /var/log/freeradius/radutmp

# Enable essential modules that exist in the base Alpine image
for m in eap mschap chap pap expiration logintime detail attr_filter preprocess realm radutmp files exec expr always digest unix; do
    [ -f "$RADD/mods-available/$m" ] && ln -sf ../mods-available/$m "$RADD/mods-enabled/$m"
done

# Enable the packaged CoA/Disconnect listener on UDP 3799.
[ -f "$RADD/sites-available/coa" ] && ln -sf ../sites-available/coa "$RADD/sites-enabled/coa"

# Generate default site config with multi-tenant SQL enabled
cat > "$RADD/sites-enabled/default" <<EOF
server default {
    listen {
        type = auth
        ipaddr = *
        port = 1812
        limit {
            max_connections = 16384
            lifetime = 0
            idle_timeout = 30
        }
    }

    listen {
        type = acct
        ipaddr = *
        port = 1813
        limit {
            max_connections = 16384
        }
    }

    listen {
        type = status
        ipaddr = *
        port = 18121
    }

    authorize {
        filter_username
        preprocess
        # cui (disabled - module not available)
        chap
        mschap
        digest
        realm

        # Multi-tenant SQL authorization
        sql

        expiration
        logintime

        eap {
            ok = return
        }

        daily
        weekly
        monthly

        files
        pap
    }

    authenticate {
        Auth-Type PAP {
            pap
        }
        Auth-Type CHAP {
            chap
        }
        Auth-Type MS-CHAP {
            mschap
        }
        Auth-Type MS-CHAPv2 {
            mschap
        }
        eap
    }

    preacct {
        preprocess
        # cui (disabled - module not available)
        realm
    }

    accounting {
        detail
        sql
        radutmp
        daily
        weekly
        monthly
    }

    session {
        radutmp
        sql
    }

    post-auth {
        sql
        eap
        attr_filter.access_reject

        Post-Auth-Type REJECT {
            attr_filter.access_reject
            sql
        }
    }

    pre-proxy {
    }

    post-proxy {
        eap
    }
}
EOF

exec "$@"
