#!/bin/sh
has_state() {
    at=$1
    while [ -n "$at" ]; do
        if [ -d "$at/.git" ]; then
            [ -d "$at/.git/sdlc" ]
            return
        fi
        if [ -f "$at/.git" ]; then
            IFS= read -r line < "$at/.git" || :
            target=${line#gitdir:}
            target=${target# }
            case $target in /*) ;; *) target=$at/$target ;; esac
            if [ -f "$target/commondir" ]; then
                IFS= read -r common < "$target/commondir" || :
                case $common in /*) target=$common ;; *) target=$target/$common ;; esac
            fi
            [ -d "$target/sdlc" ]
            return
        fi
        [ "$at" = / ] && return 1
        case $at in
            */*) at=${at%/*}; at=${at:-/} ;;
            *) return 1 ;;
        esac
    done
    return 1
}

if has_state "$PWD" || has_state "${CLAUDE_PROJECT_DIR:-}"; then
    exec python3 -I "${0%/*}/hook.py"
fi
exit 0
