#!/usr/bin/bash
set -Eeuo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

expect_no_matches() {
    local code=0
    rg "$@" || code=$?
    [[ $code == 1 ]]
}

bash -n "$ROOT/scripts/make-recovery-kit"
bash -n "$ROOT/scripts/t7-restic-backup" "$ROOT/scripts/t7-restic-lifecycle" \
    "$ROOT/scripts/t7-restic-reminder" "$ROOT/scripts/install.sh" "$ROOT/scripts/uninstall.sh" \
    "$ROOT/scripts/register-incident.sh" "$ROOT/scripts/t7-udev-verify" "$ROOT/tests/simulate-absent.sh"
PYTHONPYCACHEPREFIX=/tmp/activity-684219-pycache python3 -m py_compile \
    "$ROOT/scripts/t7-restic-metrics" "$ROOT/scripts/t7-restic-notify" "$ROOT/tests/test_behavior.py" \
    "$ROOT/scripts/t7-restic-inspect" "$ROOT/scripts/t7-dashboard" "$ROOT/scripts/t7-inspection-setup" \
    "$ROOT/scripts/t7-recover" "$ROOT/scripts/t7_recovery.py" "$ROOT/tests/test_recovery.py"
# The installed preparer is root-only. Check its exact command separately,
# then use an inert executable for unprivileged unit syntax verification.
unit_fixture=$(mktemp -d)
trap 'rm -f -- "$unit_fixture/t7-restic-vault-prepare.service"; rmdir -- "$unit_fixture"' EXIT
[[ $(grep -c '^ExecStart=' "$ROOT/systemd/t7-restic-vault-prepare.service") == 1 ]]
grep -Fxq 'ExecStart=/usr/local/sbin/op-t7-prepare' "$ROOT/systemd/t7-restic-vault-prepare.service"
sed 's|^ExecStart=/usr/local/sbin/op-t7-prepare$|ExecStart=/usr/bin/false|' \
    "$ROOT/systemd/t7-restic-vault-prepare.service" > "$unit_fixture/t7-restic-vault-prepare.service"
units=()
for unit in "$ROOT/systemd/"*.service; do
    [[ ${unit##*/} == t7-restic-vault-prepare.service ]] || units+=("$unit")
done
verify_output=$(SYSTEMD_UNIT_PATH="$unit_fixture:$ROOT/systemd/inspect:$ROOT/systemd:/usr/lib/systemd/system" \
    systemd-analyze verify --generators=no --recursive-errors=no \
    "$unit_fixture/t7-restic-vault-prepare.service" "${units[@]}" "$ROOT/systemd/"*.timer "$ROOT/systemd/inspect/"*.service \
    "$ROOT/systemd/inspect/"*.socket 2>&1 || true)
unexpected=$(sed -E '\#Command /usr/local/libexec/t7-restic-[^ ]+ is not executable: No such file or directory#d' <<<"$verify_output")
[[ -z $unexpected ]] || { printf '%s\n' "$unexpected" >&2; exit 1; }
if rg -n -i '(^|[^A-Z_])password\s*=\s*\S+|(^|[^A-Z_])token\s*=\s*\S+|gho_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+' "$ROOT" \
    --glob '!tests/static.sh' --glob '!tests/test_behavior.py' --glob '!docs/human/OPERATIONS.md'; then
    printf 'activity=684219 secret_scan=FAIL\n' >&2
    exit 1
fi
rg -q 'ACTIVITY_ID=684219' "$ROOT/scripts/t7-restic-backup"
rg -q 'S6YGNS0Y903440H' "$ROOT/scripts/t7-restic-backup"
rg -q '4c75ac03-4c73-43f8-afd9-f90db49a74fc' "$ROOT/scripts/t7-restic-backup"
rg -q 'TEST CONTROLLATO' "$ROOT/scripts/t7-restic-notify"
rg -q 'T7_TEST_FAIL_PHASE' "$ROOT/scripts/t7-restic-lifecycle"
rg -Fq 'LoadCredential=restic-password:/run/bitwarden-fedora-t7/restic_password' \
    "$ROOT/systemd/t7-restic-backup.service"
rg -Fq '/usr/local/sbin/op-runtime-read' "$ROOT/scripts/t7-restic-notify"
rg -Fq 'Requires=t7-restic-vault-prepare.service' "$ROOT/systemd/t7-restic-backup.service"
rg -Fq 'After=t7-restic-vault-prepare.service' "$ROOT/systemd/t7-restic-backup.service"
expect_no_matches -q 'openssl rand|LoadCredentialEncrypted=' "$ROOT/scripts/install.sh" \
    "$ROOT/systemd/t7-restic-backup.service"
expect_no_matches -Fq '/home/daniele/.config/telegram-notify/telegram-notify.env' \
    "$ROOT/scripts/t7-restic-lifecycle" "$ROOT/systemd/t7-restic-reminder.service"
rg -Fq '/home/daniele/.config/codex/secrets/telegram.env' \
    "$ROOT/scripts/t7-restic-lifecycle" "$ROOT/systemd/t7-restic-reminder.service"
rg -Fq 'TELEGRAM_INSERT_BOT_NOISY_BOT_TOKEN' "$ROOT/scripts/t7-restic-notify"
rg -Fq 'TELEGRAM_INSERT_BOT_NOISY_CHAT_ID' "$ROOT/scripts/t7-restic-notify"
rg -Fq 'telegram_send=failed' "$ROOT/scripts/t7-restic-notify"
rg -Fq 'notification_attempt=success' "$ROOT/scripts/t7-restic-lifecycle"
rg -Fq 'flush-queue' "$ROOT/scripts/t7-restic-notify" "$ROOT/systemd/t7-restic-notify-retry.service"
rg -Fq 'trigger_executed=no' "$ROOT/scripts/t7-udev-verify"
expect_no_matches -Fq 'udevadm trigger --action=change' "$ROOT/scripts/install.sh"
rg -Fq 'systemctl enable --now t7-restic-notify-retry.timer' "$ROOT/scripts/install.sh"
rg -Fq 'options usb-storage quirks=04e8:61fb:u' "$ROOT/config/t7-usb-storage.conf"
rg -Fq 'w- /sys/module/usb_storage/parameters/quirks - - - - 04e8:61fb:u' "$ROOT/config/t7-usb-storage-tmpfiles.conf"
rg -Fq 't7-usb-storage-tmpfiles.conf' "$ROOT/scripts/install.sh"
rg -Fq '/etc/tmpfiles.d/t7-usb-storage.conf' "$ROOT/scripts/uninstall.sh"
printf 'activity=684219 static_tests=PASS\n'
