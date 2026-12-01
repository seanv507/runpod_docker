#!/bin/bash
# usage: test_run_sh.sh IMAGE [run.sh to mount over the image's copy]
IMAGE=$1; MOUNT=(); [[ -n "$2" ]] && MOUNT=(-v "$2:/app/run.sh:ro")
pass=0; fail=0
check() { if [[ "$2" == 0 ]]; then echo "PASS  $1"; ((pass++)); else echo "FAIL  $1"; ((fail++)); fi; }
# run a job container: sets OUT and RC (124 = still running at the timeout).
# Not `timeout docker run`: run.sh as PID 1 can ignore the stop signal and hang it.
job() {
    local name=runsh-test-$$
    docker run -d --name $name "${MOUNT[@]}" "$@" >/dev/null
    RC=$(timeout "${T:-25}" docker wait $name) || RC=124
    OUT=$(docker logs $name 2>&1)
    docker rm -f $name >/dev/null 2>&1
}
# run an interactive container for a few seconds: sets OUT and STATE
interactive() {
    local name=runsh-test-i-$$
    docker run -d --name $name "${MOUNT[@]}" "$@" >/dev/null
    timeout "${T:-15}" docker wait $name >/dev/null
    STATE=$(docker inspect -f '{{.State.Running}}' $name); OUT=$(docker logs $name 2>&1)
    docker rm -f $name >/dev/null 2>&1
}

job -e JOB_CMD='echo "a  b" | tr a c; pwd' $IMAGE
[[ $RC == 0 && "$OUT" == *"c  b"* && "$OUT" == */workspace/code* ]]; check "job: succeeds, quoting and pipes work, runs in CODE_DIR (rc=$RC)" $?
job -e JOB_CMD='exit 7' $IMAGE
[[ $RC == 7 ]]; check "job: returns the command's exit code (rc=$RC)" $?
job -e JUPYTER_PASSWORD=x -e PUBLIC_KEY=x -e JOB_CMD='sleep 6; curl -s localhost:8888 >/dev/null || echo NO_JUPYTER; pgrep -x sshd >/dev/null || echo NO_SSHD; pgrep -x nginx >/dev/null || echo NO_NGINX' $IMAGE
[[ "$OUT" == *NO_JUPYTER* && "$OUT" == *NO_SSHD* && "$OUT" == *NO_NGINX* ]]; check "job: doesn't start Jupyter, SSH or nginx" $?
for bad in REPOS=file:///nope EDITABLE_INSTALLS=nope EXTRA_DOWNLOADS=http://localhost:1/x POST_SETUP_CMD=false CODE_DIR=/proc/nope; do
    job -e "$bad" -e JOB_CMD='echo JOB_"RAN"' $IMAGE
    [[ $RC != 0 && $RC != 124 && "$OUT" != *JOB_RAN* ]]; check "job: stops on a setup error, $bad (rc=$RC)" $?
done
interactive -e RUNPOD_POD_ID=fake -e JOB_CMD='echo JOB_"RAN"' $IMAGE
[[ $STATE == true && "$OUT" != *JOB_RAN* && "$OUT" == *ERROR*JOB_CMD* ]]; check "RunPod: JOB_CMD refused with an error, stays running ($STATE)" $?
interactive -e JUPYTER_PASSWORD=x -e POST_SETUP_CMD=false $IMAGE
[[ $STATE == true && "$OUT" == *"Jupyter Lab started"* && "$OUT" == *"Setup finished"* ]]; check "interactive: a setup error doesn't stop the pod ($STATE)" $?

# fake secrets, and no network, so nothing is sent anywhere
interactive --network none -e GITHUB_SSH=FAKEKEY_gh -e WANDB_API_KEY=FAKEKEY_wandb -e POST_SETUP_CMD='true FAKEKEY_post' $IMAGE
leaked=$(grep -o 'FAKEKEY_[a-z]*' <<< "$OUT" | sort -u | xargs)
[[ -z "$leaked" && "$OUT" == *"GitHub"* ]]; check "interactive: no secrets in the log (leaked: $leaked)" $?
job --network none -e JOB_CMD='true FAKEKEY_job' -e POST_SETUP_CMD='true FAKEKEY_post' $IMAGE
[[ $RC == 0 ]] && ! grep -q FAKEKEY <<< "$OUT"; check "job: no secrets in the log (rc=$RC)" $?

# a throwaway key that isn't registered anywhere
d=$(mktemp -d); ssh-keygen -q -t ed25519 -N '' -C test -f "$d/k"
job -e GITHUB_SSH="$(cat "$d/k")" -e GITHUB_SSH_PUB="$(cat "$d/k.pub")" \
    -e JOB_CMD='[[ -z "$GITHUB_SSH" ]] && ssh-add -l && grep -q "^github.com ssh-" ~/.ssh/known_hosts && echo KEY_"OK"' $IMAGE
[[ $RC == 0 && "$OUT" == *KEY_OK* && "$OUT" != *"PRIVATE KEY"* ]]; check "job: sets up the GitHub key on a fresh container (rc=$RC)" $?
rm -f "$d/k" "$d/k.pub"; rmdir "$d"

T=120 job -e REPOS='https://github.com/seanv507/criteo_boost.git#main' -e JOB_CMD='cd criteo_boost && git branch --show-current && python -m pytest -q' $IMAGE
tests=$(grep -o '[0-9]* passed' <<< "$OUT")
[[ $RC == 0 && -n "$tests" ]]; check "job: clones criteo_boost and its tests pass (rc=$RC, $tests)" $?
echo "$pass passed, $fail failed"; [[ $fail == 0 ]]
