FROM postgres:16-alpine
COPY 10-init.sql /docker-entrypoint-initdb.d/10-init.sql
RUN chmod 644 /docker-entrypoint-initdb.d/10-init.sql
