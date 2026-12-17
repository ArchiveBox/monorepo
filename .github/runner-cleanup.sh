#!/bin/bash
# Mount as both ACTIONS_RUNNER_HOOK_JOB_COMPLETED and ACTIONS_RUNNER_HOOK_JOB_STARTED
# on a dedicated, single-runner Docker container. The start hook covers a worker
# killed before it could execute its post-job steps.
set -eu

# Never sweep a host or a shared PID namespace. Preserve the whole chain from
# this hook through Runner.Worker, Runner.Listener and the image entrypoint.
[[ -f /.dockerenv && $(</proc/1/comm) == entrypoint.sh && $EUID != 0 ]] || exit 1
declare -A keep=()
pid=$$
worker=0
listener=0
while (( pid > 1 )); do
    keep[$pid]=1
    case $(<"/proc/$pid/comm") in
        Runner.Worker) worker=1 ;;
        Runner.Listener) listener=1 ;;
    esac
    stat=$(<"/proc/$pid/stat")
    read -r _ pid _ <<< "${stat##*) }"
done
(( pid == 1 && worker && listener )) || exit 1
keep[1]=1

# A detached supervisor can start another child while the Actions runner is
# enumerating processes. Rescan the private namespace after each signal, even
# for children that have changed session or been reparented to PID 1.
declare -A stopping=()
for ((attempt=0; attempt<=30; attempt++)); do
    remaining=()
    for proc in /proc/[0-9]*; do
        pid=${proc##*/}
        [[ -z ${keep[$pid]:-} ]] || continue
        kill -0 "$pid" 2>/dev/null || continue
        IFS= read -r stat 2>/dev/null < "$proc/stat" || continue
        [[ ${stat##*) } != Z\ * ]] || continue
        remaining+=("$pid")
        if (( attempt >= 20 )); then
            kill -KILL "$pid" 2>/dev/null || :
        elif [[ -z ${stopping[$pid]:-} ]]; then
            stopping[$pid]=1
            kill -TERM "$pid" 2>/dev/null || :
        fi
    done
    if (( ! ${#remaining[@]} )); then
        echo "Runner cleanup complete (${#stopping[@]} processes)"
        exit 0
    fi
    sleep 0.1
done

echo "Runner cleanup failed for PIDs ${remaining[*]}" >&2
exit 1
