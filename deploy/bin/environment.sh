#!/usr/bin/env bash

load_environment_file() {
    local source_file=$1 line key value
    if [[ ! -r $source_file ]]; then
        printf 'EnvironmentFile is unreadable.\n' >&2
        return 1
    fi
    while IFS= read -r line || [[ -n $line ]]; do
        if [[ $line =~ ^[[:space:]]*([A-Z_][A-Z_0-9]*)=(.*)$ ]]; then
            key=${BASH_REMATCH[1]}
            value=${BASH_REMATCH[2]}
            if [[ $value == \"*\" || $value == \'*\' ]]; then
                value=${value:1:${#value}-2}
            fi
            export "$key=$value"
        fi
    done < "$source_file"
}
