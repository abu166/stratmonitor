#!/usr/bin/env bash

export PGDATABASE=${POSTGRES_DB:?Set POSTGRES_DB in EnvironmentFile}
export PGUSER=${POSTGRES_USER:?Set POSTGRES_USER in EnvironmentFile}
export PGPASSWORD=${POSTGRES_PASSWORD:-}
export PGHOST=${POSTGRES_HOST:-localhost}
export PGPORT=${POSTGRES_PORT:-5432}
export PGCONNECT_TIMEOUT=5
