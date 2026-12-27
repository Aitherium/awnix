#!/bin/sh
# awnix-aws-ami -- build an awnix image into an AMI in YOUR AWS account.
#
#   curl -fsSL https://raw.githubusercontent.com/Aitherium/awnix/main/awnix-aws-ami.sh \
#     | sh -s -- --region us-east-1 --cidr "$(curl -fsSL https://checkip.amazonaws.com)/32"
#
# WHAT IT DOES, in order and with nothing hidden:
#   1. checks for podman (or docker), the aws CLI, and AWS credentials that answer
#   2. creates or reuses an S3 bucket in your account and region
#   3. creates or reuses the AWS `vmimport` service role the EC2 import needs
#   4. runs bootc-image-builder --type ami against the PUBLIC ghcr.io image,
#      streaming its log and reading the AMI id it registers
#   5. creates or reuses a security group that opens ONLY port 22 (plus 9443
#      with --console), and prints a ready `aws ec2 run-instances` command
#
# WHERE IT RUNS: AWS CloudShell, or any Linux box with podman/docker, the aws
# CLI and credentials. Nothing here is ours: the bucket, the role, the AMI, the
# snapshot and any instance are created in YOUR account with YOUR credentials,
# and you pay AWS for them. The image is pulled anonymously from ghcr.io.
#
# WHAT IT REFUSES: a variant that is not one of the four public ones; a missing
# public key file; a key file that is not an OpenSSH public key; an existing
# `vmimport` inline policy it would have to overwrite (use --force-policy);
# launching with no way to sign in (no --key-name and no --ssh-key).
#
# --dry-run prints every step and the exact commands, calling neither AWS nor a
# container engine. --print-plan prints the same as stable key=value lines plus
# the bootc-image-builder argv and both IAM policies, for tests.
set -eu

PROG=awnix-aws-ami
BIB_IMAGE=quay.io/centos-bootc/bootc-image-builder:latest
REGISTRY=ghcr.io/aitherium
DEFAULT_VARIANT=awnix-ai-full
DEFAULT_TAG=2026.12.13
DEFAULT_INSTANCE_TYPE=t3.medium

VARIANT=$DEFAULT_VARIANT
TAG=$DEFAULT_TAG
REGION=${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}
BUCKET=${AWNIX_AMI_BUCKET:-}
AMI_NAME=${AWNIX_AMI_NAME:-}
ACCOUNT=${AWNIX_AMI_ACCOUNT:-}
ARCH=${AWNIX_AMI_ARCH:-}
KEY_NAME=${AWNIX_AMI_KEY_NAME:-}
SSH_KEY_FILE=${AWNIX_AMI_SSH_KEY:-}
USER_NAME=${AWNIX_AMI_USER:-admin}
USER_SET=0
INSTANCE_TYPE=${AWNIX_AMI_INSTANCE_TYPE:-$DEFAULT_INSTANCE_TYPE}
CIDR=${AWNIX_AMI_CIDR:-}
ALLOW_OPEN_CIDR=0
SG_NAME=${AWNIX_AMI_SG_NAME:-awnix-ssh}
CONSOLE=0
LAUNCH=0
CLEANUP=0
SELF_TEST=0
DRY=0
PLAN=0
FORCE_POLICY=0
ENGINE=${AWNIX_AMI_ENGINE:-}
SELINUX=${AWNIX_AMI_SELINUX:-}
OUT_DIR=""
USERDATA=""
LOG=""
AMI_ID=""
SNAPSHOT_ID=""
IMAGE=""

say()  { printf '%s: %s\n' "$PROG" "$*" >&2; }
die()  { printf '%s: REFUSED: %s\n' "$PROG" "$*" >&2; exit 1; }
plan() { printf '%s\n' "$*"; }

usage() {
    cat <<'USAGE'
awnix-aws-ami -- build an awnix image into an AMI in your own AWS account.

  sh awnix-aws-ami.sh [options]

  --variant NAME        awnix | awnix-ai | awnix-full | awnix-ai-full
                        (default: awnix-ai-full)
  --tag TAG             image tag, e.g. 2026.12.13 or beta (default: 2026.12.13)
  --region REGION       AWS region (default: $AWS_REGION, else us-east-1)
  --bucket NAME         S3 bucket for the import; created if absent
                        (default: awnix-ami-<account>-<region>)
  --ami-name NAME       registered AMI name
                        (default: awnix-<variant>-<tag>-<date>)
  --account ID          AWS account id for the default bucket name
  --arch ARCH           x86_64 or aarch64 (arm64 is accepted)
  --key-name NAME       an existing EC2 keypair to launch with
  --ssh-key PATH        an OpenSSH .pub file; cloud-init installs it for --user
  --user NAME           admin user cloud-init creates with --ssh-key (default: admin; --key-name alone uses cloud-user)
  --instance-type TYPE  launch type (default: t3.medium, 4 GiB)
  --cidr CIDR           source IPv4 CIDR for the security group (required for
                        real runs, e.g. 203.0.113.10/32; wide-open 0.0.0.0/0
                        is refused unless --allow-open-cidr is also passed)
  --allow-open-cidr     explicitly permit wide-open 0.0.0.0/0 security group ingress
  --console             also open 9443 (the on-box web console)
  --launch              run the printed aws ec2 run-instances command
  --dry-run             print every step and command; touch nothing
  --print-plan          stable machine output (argv + IAM policies); no calls
  --cleanup             print the exact commands that remove what this made
  --force-policy        replace an existing `vmimport` inline policy
  --self-test           pure checks of the argv and policy builders
  -h, --help            this text

COST: you pay AWS, not us. The build runs in this shell, not on a rented box.
Transient S3 storage holds the raw image for minutes (bootc-image-builder
deletes the object itself). The AMI is an EBS snapshot billed per GB-month;
a launched t3.medium is about $0.042/hour on-demand. A one-off build is cents.
USAGE
}

variant_ok() {
    case "$1" in
        awnix|awnix-ai|awnix-full|awnix-ai-full) return 0 ;;
        *) return 1 ;;
    esac
}

clean_arch() {
    case "$1" in
        x86_64|amd64) printf 'x86_64\n' ;;
        aarch64|arm64) printf 'aarch64\n' ;;
        *) return 1 ;;
    esac
}

sanitize_name() {
    printf '%s' "$1" \
        | tr '[:upper:]' '[:lower:]' \
        | sed 's/[^a-z0-9._-]/-/g; s/--*/-/g; s/^-//; s/-$//' \
        | cut -c1-128
}

pubkey_ok() {
    case "$1" in
        "ssh-"*\ *|"ecdsa-"*\ *) return 0 ;;
        *) return 1 ;;
    esac
}

cidr_is_open() {
    case "$1" in
        */0|::/0) return 0 ;;
        *) return 1 ;;
    esac
}

cidr_ok() {
    case "$1" in
        *[!0-9./]*|"") return 1 ;;
    esac
    printf '%s\n' "$1" | grep -Eq '^(0|[1-9][0-9]{0,2})(\.(0|[1-9][0-9]{0,2})){3}/(0|[1-9][0-9]?)$' || return 1
    old_ifs=$IFS
    IFS=./
    # shellcheck disable=SC2086
    set -- $1
    IFS=$old_ifs
    [ $# -eq 5 ] || return 1
    for o in "$1" "$2" "$3" "$4"; do
        [ "$o" -ge 0 ] && [ "$o" -le 255 ] 2>/dev/null || return 1
    done
    [ "$5" -ge 0 ] && [ "$5" -le 32 ] 2>/dev/null || return 1
    return 0
}

image_ref() {
    printf '%s/%s:%s\n' "$REGISTRY" "$VARIANT" "$TAG"
}

sg_ports() {
    printf '22'
    if [ "$CONSOLE" -eq 1 ]; then printf ' 9443'; fi
    printf '\n'
}

# The exact argv handed to bootc-image-builder, one element per line.
bib_argv() {
    printf '%s\n' \
        "--type" "ami" \
        "--aws-ami-name" "$AMI_NAME" \
        "--aws-bucket" "$BUCKET" \
        "--aws-region" "$REGION"
    if [ -n "$ARCH" ]; then
        printf '%s\n' "--target-arch" "$ARCH"
    fi
    printf '%s\n' "$IMAGE"
}

bib_argv_line() {
    bib_argv | tr '\n' ' ' | sed 's/ *$//'
}

engine_pull_flag() {
    case "$ENGINE" in
        *podman*) printf '%s\n' "--pull=newer" ;;
        *)        printf '%s\n' "--pull=always" ;;
    esac
}

ssh_login_user() {
    if [ -n "$SSH_KEY_FILE" ]; then
        printf '%s\n' "$USER_NAME"
    else
        printf '%s\n' "cloud-user"
    fi
}

# The exact argv handed to the container engine (engine name excluded).
container_argv_lines() {
    printf '%s\n' "run" "--rm" "--privileged" "$(engine_pull_flag)"
    if [ "$SELINUX" -eq 1 ]; then
        printf '%s\n' "--security-opt" "label=type:unconfined_t"
    fi
    if [ -n "${AWS_CREDS_MOUNT:-}" ]; then
        printf '%s\n' "-v" "$AWS_CREDS_MOUNT"
    fi
    printf '%s\n' "-v" "$OUT_DIR:/output"
    for v in AWS_REGION AWS_DEFAULT_REGION AWS_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN; do
        if printenv "$v" >/dev/null 2>&1; then
            printf '%s\n' "--env" "$v"
        fi
    done
    printf '%s\n' "$BIB_IMAGE"
    bib_argv
}

container_argv_line() {
    container_argv_lines | tr '\n' ' ' | sed 's/ *$//'
}

trust_policy() {
    cat <<'JSON'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "vmie.amazonaws.com"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "sts:ExternalId": "vmimport"
        }
      }
    }
  ]
}
JSON
}

role_policy() {
    cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "s3:GetBucketLocation",
        "s3:GetObject",
        "s3:ListBucket"
      ],
      "Resource": [
        "arn:aws:s3:::$BUCKET",
        "arn:aws:s3:::$BUCKET/*"
      ]
    },
    {
      "Effect": "Allow",
      "Action": [
        "ec2:ModifySnapshotAttribute",
        "ec2:CopySnapshot",
        "ec2:RegisterImage",
        "ec2:Describe*"
      ],
      "Resource": "*"
    }
  ]
}
JSON
}

detect_engine() {
    if [ -n "${AWNIX_AMI_ENGINE:-}" ]; then
        ENGINE=$AWNIX_AMI_ENGINE
    elif command -v podman >/dev/null 2>&1; then
        ENGINE=podman
    elif command -v docker >/dev/null 2>&1; then
        ENGINE=docker
    else
        ENGINE=podman
    fi
}

detect_selinux() {
    if [ -n "${AWNIX_AMI_SELINUX:-}" ]; then
        case "$AWNIX_AMI_SELINUX" in
            0|1) SELINUX=$AWNIX_AMI_SELINUX; return ;;
            *) die "AWNIX_AMI_SELINUX must be 0 or 1" ;;
        esac
    fi
    if command -v getenforce >/dev/null 2>&1; then
        case "$(getenforce 2>/dev/null || true)" in
            Enforcing|Permissive) SELINUX=1; return ;;
        esac
    fi
    SELINUX=0
}

resolve_defaults() {
    detect_engine
    detect_selinux
    IMAGE=$(image_ref)
    if [ -z "$AMI_NAME" ]; then
        AMI_NAME=$(sanitize_name "$VARIANT-$TAG-${AWNIX_AMI_DATE:-$(date -u +%Y-%m-%d)}")
    fi
    if [ -z "$ARCH" ]; then
        case "$(uname -m 2>/dev/null || true)" in
            aarch64|arm64) ARCH=aarch64 ;;
            *) ARCH=x86_64 ;;
        esac
    fi
    if [ -z "$OUT_DIR" ]; then
        if [ "$DRY" -eq 0 ] && [ "$PLAN" -eq 0 ] && [ "$CLEANUP" -eq 0 ]; then
            OUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/awnix-ami-output.XXXXXX")" || die "failed to create temp output dir"
        else
            OUT_DIR=${TMPDIR:-/tmp}/awnix-ami-output
        fi
    fi
    USERDATA=$OUT_DIR/user-data.yaml
    if [ -z "$BUCKET" ]; then
        if [ -n "$ACCOUNT" ]; then
            BUCKET="awnix-ami-$ACCOUNT-$REGION"
        else
            BUCKET="awnix-ami-<account-id>-$REGION"
        fi
    fi
    if [ -d "${HOME:-}/.aws" ]; then
        AWS_CREDS_MOUNT="${HOME}/.aws:/root/.aws:ro"
    else
        AWS_CREDS_MOUNT=""
    fi
}

validate_args() {
    variant_ok "$VARIANT" || die "--variant wants one of awnix, awnix-ai, awnix-full, awnix-ai-full (got $VARIANT)"
    case "$TAG" in
        *[!A-Za-z0-9._-]*) die "--tag contains characters an image tag cannot carry: $TAG" ;;
        "") die "--tag is empty" ;;
    esac
    case "$REGION" in
        "" ) die "--region is empty" ;;
        *[!a-z0-9-]*) die "--region looks wrong: $REGION" ;;
    esac
    case "$BUCKET" in
        *"<account-id>"*) : ;;
        *[!a-z0-9.-]*|.*) die "--bucket must be a valid S3 name: $BUCKET" ;;
    esac
    if [ -n "$SSH_KEY_FILE" ]; then
        [ -f "$SSH_KEY_FILE" ] || die "no such public key file: $SSH_KEY_FILE"
        if ! pubkey_ok "$(sed -n '1p' "$SSH_KEY_FILE")"; then
            die "$SSH_KEY_FILE is not an OpenSSH public key (expected ssh-ed25519/ssh-rsa/ecdsa-...)"
        fi
    fi
    if [ -n "$CIDR" ]; then
        cidr_ok "$CIDR" || die "--cidr must be a valid IPv4 CIDR (e.g. 203.0.113.10/32), got: $CIDR"
        if cidr_is_open "$CIDR"; then
            if [ "$ALLOW_OPEN_CIDR" -ne 1 ]; then
                die "refusing wide-open CIDR $CIDR without --allow-open-cidr (use --cidr <your-ip>/32 to restrict SSH/console)"
            fi
            say "WARNING: wide-open CIDR $CIDR enabled via --allow-open-cidr (ports: $(sg_ports))"
        fi
    fi
    if [ "$LAUNCH" -eq 1 ] && [ -z "$KEY_NAME" ] && [ -z "$SSH_KEY_FILE" ]; then
        die "--launch needs --key-name (an existing EC2 keypair) or --ssh-key (a .pub file), or the box is unreachable"
    fi
}

emit_plan() {
    plan "engine=$ENGINE"
    plan "selinux=$SELINUX"
    plan "variant=$VARIANT"
    plan "tag=$TAG"
    plan "region=$REGION"
    plan "bucket=$BUCKET"
    plan "ami_name=$AMI_NAME"
    plan "arch=$ARCH"
    plan "image=$IMAGE"
    plan "sg_name=$SG_NAME"
    plan "sg_ports=$(sg_ports)"
    plan "cidr=${CIDR:-<your-ip>/32}"
    plan "instance_type=$INSTANCE_TYPE"
    plan "BIB_ARGV: $(bib_argv_line)"
    plan "RUN_ARGV: $ENGINE $(container_argv_line)"
    plan "IAM_TRUST_POLICY_BEGIN"
    trust_policy
    plan "IAM_TRUST_POLICY_END"
    plan "IAM_ROLE_POLICY_BEGIN"
    role_policy
    plan "IAM_ROLE_POLICY_END"
}

emit_dry_run() {
    say "dry run: no AWS call is made and no container runs"
    printf '\n  1. tools + credentials\n     aws sts get-caller-identity\n'
    printf '  2. bucket\n     aws s3api head-bucket --bucket %s   (create it when absent)\n' "$BUCKET"
    printf '  3. role\n     aws iam get-role --role-name vmimport   (create it when absent)\n'
    printf '     policy for s3://%s:\n' "$BUCKET"
    role_policy | sed 's/^/       /'
    printf '  4. build + upload (15-45 minutes)\n     %s %s\n' "$ENGINE" "$(container_argv_line)"
    printf '  5. launch\n     security group %s, ports %s, cidr %s\n' "$SG_NAME" "$(sg_ports)" "${CIDR:-<your-ip>/32 (pass --cidr)}"
    printf '     %s\n\n' "$(launch_cmd '<ami-id>' '<sg-id>')"
    say "cost: EBS snapshot for the AMI (GB-month) + any instance you launch; S3 is transient"
    say "nothing was created"
}

preflight() {
    if [ -z "$CIDR" ]; then
        die "--cidr is required for real runs so SSH/console is not opened to 0.0.0.0/0 (example: --cidr \$(curl -fsSL https://checkip.amazonaws.com)/32, or pass --cidr 0.0.0.0/0 --allow-open-cidr)"
    fi
    command -v aws >/dev/null 2>&1 || die "the aws CLI is not on PATH (CloudShell has it; elsewhere install AWS CLI v2)"
    command -v "$ENGINE" >/dev/null 2>&1 || die "$ENGINE is not on PATH; install podman or docker and run again"

    ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || true)
    if [ -z "$ACCOUNT" ] || [ "$ACCOUNT" = "None" ]; then
        die "AWS credentials do not answer; run 'aws configure' or 'aws sso login' first"
    fi
    case "$BUCKET" in
        *"<account-id>"*) BUCKET="awnix-ami-$ACCOUNT-$REGION" ;;
    esac
    say "account $ACCOUNT, region $REGION, engine $ENGINE"

    [ ! -L "$OUT_DIR" ] || die "refusing to use symlink output dir: $OUT_DIR"
    mkdir -p "$OUT_DIR"
    FREE_KB=$(df -Pk "$OUT_DIR" | awk 'NR==2 {print $4}')
    NEED_KB=$(( (${AWNIX_AMI_MIN_FREE_GB:-20}) * 1024 * 1024 ))
    if [ "${FREE_KB:-0}" -lt "$NEED_KB" ]; then
        die "not enough free space under $OUT_DIR: need about $((NEED_KB / 1024 / 1024)) GiB, have $((FREE_KB / 1024 / 1024)) GiB (set AWNIX_AMI_MIN_FREE_GB to override)"
    fi
}

ensure_bucket() {
    if aws s3api head-bucket --bucket "$BUCKET" >/dev/null 2>&1; then
        say "bucket s3://$BUCKET exists"
    else
        say "creating bucket s3://$BUCKET in $REGION"
        if [ "$REGION" = "us-east-1" ]; then
            aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" >/dev/null
        else
            aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
                --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null
        fi
    fi
}

ensure_role() {
    if aws iam get-role --role-name vmimport >/dev/null 2>&1; then
        say "IAM role vmimport exists"
        if aws iam get-role-policy --role-name vmimport --policy-name vmimport >/dev/null 2>&1; then
            if ! aws iam get-role-policy --role-name vmimport --policy-name vmimport 2>/dev/null | grep -q "$BUCKET"; then
                if [ "$FORCE_POLICY" -ne 1 ]; then
                    printf '\nThe existing vmimport inline policy does not name %s. It may serve other buckets,\n' "$BUCKET" >&2
                    printf 'so this script will not overwrite it. Add these two resources to its s3 statement:\n\n' >&2
                    printf '  arn:aws:s3:::%s\n  arn:aws:s3:::%s/*\n\n' "$BUCKET" "$BUCKET" >&2
                    printf 'or re-run with --force-policy to replace that policy with the one below:\n\n' >&2
                    role_policy >&2
                    die "refusing to change another bucket's import policy"
                fi
                TMP_JSON=$(mktemp)
                role_policy > "$TMP_JSON"
                aws iam put-role-policy --role-name vmimport --policy-name vmimport --policy-document "file://$TMP_JSON"
                rm -f "$TMP_JSON"
                say "replaced the vmimport inline policy (--force-policy)"
            fi
        else
            TMP_JSON=$(mktemp)
            role_policy > "$TMP_JSON"
            aws iam put-role-policy --role-name vmimport --policy-name vmimport --policy-document "file://$TMP_JSON"
            rm -f "$TMP_JSON"
            say "added the vmimport inline policy"
        fi
    else
        TMP_TRUST=$(mktemp)
        TMP_JSON=$(mktemp)
        trust_policy > "$TMP_TRUST"
        role_policy > "$TMP_JSON"
        say "creating IAM role vmimport"
        aws iam create-role --role-name vmimport --assume-role-policy-document "file://$TMP_TRUST" >/dev/null
        aws iam put-role-policy --role-name vmimport --policy-name vmimport --policy-document "file://$TMP_JSON"
        rm -f "$TMP_TRUST" "$TMP_JSON"
    fi
    say "note: the caller also needs iam:PassRole on arn:aws:iam::<account>:role/vmimport"
}

run_bib() {
    [ ! -L "$OUT_DIR" ] || die "refusing to use symlink output dir: $OUT_DIR"
    mkdir -p "$OUT_DIR"
    LOG=$OUT_DIR/bootc-image-builder.log
    say "building $IMAGE and uploading to s3://$BUCKET (this is the long step)"
    { if run_container 2>&1; then printf '0\n' >"$OUT_DIR/engine.rc"; else printf '1\n' >"$OUT_DIR/engine.rc"; fi; } | tee "$LOG"
    ENGINE_RC=$(sed -n '1p' "$OUT_DIR/engine.rc" 2>/dev/null || true)
    AMI_ID=$(sed -n 's/^AMI registered: \(ami-[0-9a-fA-F][0-9a-fA-F]*\)$/\1/p' "$LOG" | tail -n 1)
    SNAPSHOT_ID=$(sed -n 's/^Snapshot ID: \(snap-[0-9a-fA-F][0-9a-fA-F]*\)$/\1/p' "$LOG" | tail -n 1)
    if [ -z "$AMI_ID" ]; then
        tail -n 80 "$LOG" >&2 || true
        die "no AMI was registered (bootc-image-builder exit ${ENGINE_RC:-unknown}); the log is $LOG"
    fi
    say "registered AMI $AMI_ID (snapshot ${SNAPSHOT_ID:-unknown})"
}

run_container() {
    set --
    while IFS= read -r arg; do
        set -- "$@" "$arg"
    done <<EOF
$(container_argv_lines)
EOF
    "$ENGINE" "$@"
}

ensure_sg() {
    SG_ID=$(aws ec2 describe-security-groups \
        --region "$REGION" \
        --filters "Name=group-name,Values=$SG_NAME" \
        --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || true)
    if [ -z "${SG_ID:-}" ] || [ "$SG_ID" = "None" ]; then
        SG_ID=$(aws ec2 create-security-group \
            --region "$REGION" \
            --group-name "$SG_NAME" \
            --description "awnix AMI: SSH only (and 9443 with --console)" \
            --query GroupId --output text)
        say "created security group $SG_NAME ($SG_ID)"
    else
        say "reusing security group $SG_NAME ($SG_ID)"
    fi
    for port in $(sg_ports); do
        aws ec2 authorize-security-group-ingress \
            --region "$REGION" \
            --group-id "$SG_ID" --protocol tcp --port "$port" --cidr "$CIDR" >/dev/null 2>&1 || true
    done
    say "ingress: $(sg_ports) from $CIDR"
}

write_user_data() {
    [ -n "$SSH_KEY_FILE" ] || return 0
    [ ! -L "$OUT_DIR" ] || die "refusing to use symlink output dir: $OUT_DIR"
    [ ! -L "$USERDATA" ] || die "refusing to overwrite symlink: $USERDATA"
    KEYLINE=$(sed -n '1p' "$SSH_KEY_FILE")
    (
        umask 077
        cat > "$USERDATA" <<EOF
#cloud-config
users:
  - default
  - name: $USER_NAME
    groups: wheel
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: true
    ssh_authorized_keys:
      - $KEYLINE
EOF
    )
    chmod 600 "$USERDATA"
    say "user-data written for $USER_NAME: $USERDATA"
}

launch_cmd() {
    printf 'aws ec2 run-instances --region %s --image-id %s --instance-type %s --security-group-ids %s' \
        "$REGION" "${1:-<ami-id>}" "$INSTANCE_TYPE" "${2:-<sg-id>}"
    if [ -n "$KEY_NAME" ]; then printf ' --key-name %s' "$KEY_NAME"; fi
    if [ -n "$SSH_KEY_FILE" ]; then printf ' --user-data file://%s' "$USERDATA"; fi
    printf '\n'
}

launch() {
    say "launching $INSTANCE_TYPE in $REGION"
    set -- aws ec2 run-instances --region "$REGION" \
        --image-id "$AMI_ID" --instance-type "$INSTANCE_TYPE" \
        --security-group-ids "$SG_ID"
    if [ -n "$KEY_NAME" ]; then
        set -- "$@" --key-name "$KEY_NAME"
    fi
    if [ -n "$SSH_KEY_FILE" ]; then
        set -- "$@" --user-data "file://$USERDATA"
    fi
    IID=$("$@" --query 'Instances[0].InstanceId' --output text)
    aws ec2 wait instance-running --region "$REGION" --instance-ids "$IID"
    IP=$(aws ec2 describe-instances --region "$REGION" --instance-ids "$IID" \
        --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
    say "instance $IID running; ssh $(ssh_login_user)@$IP (console: https://$IP:9443 when --console was used)"
}

cleanup_notes() {
    printf '\nCleanup, when you no longer want these (all in YOUR account):\n'
    printf '  aws ec2 deregister-image --region %s --image-id %s\n' "$REGION" "${AMI_ID:-<ami-id>}"
    printf '  aws ec2 delete-snapshot --region %s --snapshot-id %s\n' "$REGION" "${SNAPSHOT_ID:-<snapshot-id>}"
    printf '  aws ec2 delete-security-group --region %s --group-id %s\n' "$REGION" "${SG_ID:-<security-group-id>}"
    printf '  aws s3 rb s3://%s --force    # only if the bucket is yours and empty of everything else\n' "$BUCKET"
    printf '  aws iam delete-role-policy --role-name vmimport --policy-name vmimport\n'
    printf '  aws iam delete-role --role-name vmimport    # only if nothing else in the account uses it\n'
    printf '  rm -rf %s    # add sudo if the container wrote these files as root\n' "${OUT_DIR:-<output-dir>}"
}

finish() {
    printf '\nAMI: %s   region: %s   snapshot: %s\n' "$AMI_ID" "$REGION" "${SNAPSHOT_ID:-unknown}"
    printf 'Launch it with:\n  %s' "$(launch_cmd "$AMI_ID" "$SG_ID")"
    printf '\nThe AMI and its snapshot live in YOUR account and bill there.\n'
    cleanup_notes
}

self_test() {
    checks=0
    expect() { # name actual expected
        if [ "$2" != "$3" ]; then
            printf '%s: self-test FAILED: %s\n  got:  %s\n  want: %s\n' "$PROG" "$1" "$2" "$3" >&2
            exit 1
        fi
        checks=$((checks + 1))
    }
    expect "sanitize upper/space/slash" "$(sanitize_name 'Awnix AI/Full:latest')" "awnix-ai-full-latest"
    expect "arch arm64" "$(clean_arch arm64)" "aarch64"
    expect "arch x86_64" "$(clean_arch x86_64)" "x86_64"

    VARIANT=awnix-ai-full
    TAG=latest
    REGION=us-east-1
    BUCKET=awnix-ami-test
    AMI_NAME=awnix-ai-full-latest-2026-11-21
    ARCH=x86_64
    IMAGE=$(image_ref)
    CONSOLE=0
    expect "bib argv" "$(bib_argv_line)" \
        "--type ami --aws-ami-name awnix-ai-full-latest-2026-11-21 --aws-bucket awnix-ami-test --aws-region us-east-1 --target-arch x86_64 ghcr.io/aitherium/awnix-ai-full:latest"
    ARCH=
    expect "bib argv without arch" "$(bib_argv_line)" \
        "--type ami --aws-ami-name awnix-ai-full-latest-2026-11-21 --aws-bucket awnix-ami-test --aws-region us-east-1 ghcr.io/aitherium/awnix-ai-full:latest"
    expect "ports ssh only" "$(sg_ports)" "22"
    CONSOLE=1
    expect "ports ssh + console" "$(sg_ports)" "22 9443"
    CONSOLE=0

    if ! trust_policy | grep -q '"Service": "vmie.amazonaws.com"'; then
        printf '%s: self-test FAILED: trust policy has no vmie service\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if ! trust_policy | grep -q '"sts:ExternalId": "vmimport"'; then
        printf '%s: self-test FAILED: trust policy has no vmimport external id\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    for want in \
        '"arn:aws:s3:::awnix-ami-test"' \
        '"arn:aws:s3:::awnix-ami-test/*"' \
        '"s3:GetBucketLocation"' \
        '"s3:GetObject"' \
        '"ec2:RegisterImage"' \
        '"ec2:ModifySnapshotAttribute"'; do
        if ! role_policy | grep -qF "$want"; then
            printf '%s: self-test FAILED: role policy missing %s\n' "$PROG" "$want" >&2; exit 1
        fi
        checks=$((checks + 1))
    done

    if ! { variant_ok awnix && variant_ok awnix-ai && variant_ok awnix-full && variant_ok awnix-ai-full; }; then
        printf '%s: self-test FAILED: valid variant rejected\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if variant_ok '../evil' || variant_ok 'awnix:x' || variant_ok ''; then
        printf '%s: self-test FAILED: invalid variant accepted\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if ! pubkey_ok 'ssh-ed25519 AAAA test@host'; then
        printf '%s: self-test FAILED: valid key rejected\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if pubkey_ok 'not a key' || pubkey_ok '-----BEGIN ''OPENSSH PRIVATE KEY-----'; then
        printf '%s: self-test FAILED: bad key accepted\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))

    if ! cidr_ok '203.0.113.10/32'; then
        printf '%s: self-test FAILED: valid /32 CIDR rejected\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if ! cidr_ok '10.0.0.0/8'; then
        printf '%s: self-test FAILED: valid /8 CIDR rejected\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if ! cidr_ok '0.0.0.0/0'; then
        printf '%s: self-test FAILED: syntactically valid 0.0.0.0/0 rejected by cidr_ok\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    for bad_cidr in 'not-a-cidr' '999.0.0.1/32' '1.2.3.4/33' '' '1/2/3/4/5' '1.2.3.4.5' '1.2.3.4.24' '1.2.3.4/32/' '0.0.0.0/00' '00.0.0.0/0' '0.0.0.0/0/'; do
        if cidr_ok "$bad_cidr"; then
            printf '%s: self-test FAILED: invalid CIDR accepted: %s\n' "$PROG" "$bad_cidr" >&2; exit 1
        fi
        checks=$((checks + 1))
    done
    for open_cidr in '0.0.0.0/0' '10.0.0.0/0' '1.2.3.4/0' '::/0'; do
        if ! cidr_is_open "$open_cidr"; then
            printf '%s: self-test FAILED: %s not classified as open\n' "$PROG" "$open_cidr" >&2; exit 1
        fi
        checks=$((checks + 1))
    done
    if cidr_is_open '203.0.113.10/32' || cidr_is_open '10.0.0.0/8'; then
        printf '%s: self-test FAILED: restricted CIDR misclassified as open\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))
    if [ -z "${AWNIX_AMI_CIDR:-}" ] && cidr_is_open "$CIDR"; then
        printf '%s: self-test FAILED: default CIDR must not be wide-open 0.0.0.0/0\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))

    if [ "$DEFAULT_TAG" = "latest" ]; then
        printf '%s: self-test FAILED: DEFAULT_TAG must not be stale latest\n' "$PROG" >&2; exit 1
    fi
    checks=$((checks + 1))

    ENGINE=podman; SELINUX=0; OUT_DIR=/tmp/t; AWS_CREDS_MOUNT=""
    case "$(container_argv_line)" in
        *"--pull=newer"*) checks=$((checks + 1)) ;;
        *) printf '%s: self-test FAILED: podman argv missing --pull=newer\n' "$PROG" >&2; exit 1 ;;
    esac
    ENGINE=docker; SELINUX=0; OUT_DIR=/tmp/t; AWS_CREDS_MOUNT=""
    _docker_argv=$(container_argv_line)
    case "$_docker_argv" in
        *"--pull=newer"*) printf '%s: self-test FAILED: docker argv must not use --pull=newer\n' "$PROG" >&2; exit 1 ;;
        *"--pull=always"*) checks=$((checks + 1)) ;;
        *) printf '%s: self-test FAILED: docker argv missing --pull=always\n' "$PROG" >&2; exit 1 ;;
    esac

    SSH_KEY_FILE=""; AWNIX_AMI_USER=""; USER_SET=0; USER_NAME=admin
    expect "ssh_login_user key-name only" "$(ssh_login_user)" "cloud-user"
    SSH_KEY_FILE="/tmp/k.pub"; AWNIX_AMI_USER=""; USER_SET=0; USER_NAME=admin
    expect "ssh_login_user with ssh-key" "$(ssh_login_user)" "admin"
    SSH_KEY_FILE=""; AWNIX_AMI_USER=""; USER_SET=1; USER_NAME=ops
    expect "ssh_login_user without ssh-key ignores --user" "$(ssh_login_user)" "cloud-user"
    SSH_KEY_FILE="/tmp/k.pub"; USER_SET=1; USER_NAME=ops
    expect "ssh_login_user with ssh-key and --user" "$(ssh_login_user)" "ops"
    REGION="eu-west-1"; INSTANCE_TYPE="t3.medium"; KEY_NAME="mykey"; USERDATA="/tmp/ud.yaml"
    expect "launch_cmd includes --region and both auth flags" "$(launch_cmd ami-1 sg-1)" \
        "aws ec2 run-instances --region eu-west-1 --image-id ami-1 --instance-type t3.medium --security-group-ids sg-1 --key-name mykey --user-data file:///tmp/ud.yaml"
    case "$(emit_dry_run)" in
        *"aws ec2 run-instances --region eu-west-1 --image-id <ami-id>"*) checks=$((checks + 1)) ;;
        *) printf '%s: self-test FAILED: emit_dry_run missing --region eu-west-1\n' "$PROG" >&2; exit 1 ;;
    esac
    printf '%s: self-test OK (%d checks)\n' "$PROG" "$checks"
}

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --variant|-v) [ $# -ge 2 ] || die "--variant needs a value"; VARIANT=$2; shift 2 ;;
            --tag) [ $# -ge 2 ] || die "--tag needs a value"; TAG=$2; shift 2 ;;
            --region) [ $# -ge 2 ] || die "--region needs a value"; REGION=$2; shift 2 ;;
            --bucket) [ $# -ge 2 ] || die "--bucket needs a value"; BUCKET=$2; shift 2 ;;
            --ami-name) [ $# -ge 2 ] || die "--ami-name needs a value"; AMI_NAME=$2; shift 2 ;;
            --account) [ $# -ge 2 ] || die "--account needs a value"; ACCOUNT=$2; shift 2 ;;
            --arch) [ $# -ge 2 ] || die "--arch needs a value"; ARCH=$(clean_arch "$2") || die "--arch wants x86_64 or aarch64"; shift 2 ;;
            --key-name) [ $# -ge 2 ] || die "--key-name needs a value"; KEY_NAME=$2; shift 2 ;;
            --ssh-key) [ $# -ge 2 ] || die "--ssh-key needs a value"; SSH_KEY_FILE=$2; shift 2 ;;
            --user) [ $# -ge 2 ] || die "--user needs a value"; USER_SET=1; USER_NAME=$2; shift 2 ;;
            --instance-type) [ $# -ge 2 ] || die "--instance-type needs a value"; INSTANCE_TYPE=$2; shift 2 ;;
            --cidr) [ $# -ge 2 ] || die "--cidr needs a value"; CIDR=$2; shift 2 ;;
            --allow-open-cidr) ALLOW_OPEN_CIDR=1; shift ;;
            --console) CONSOLE=1; shift ;;
            --launch) LAUNCH=1; shift ;;
            --dry-run) DRY=1; shift ;;
            --print-plan) PLAN=1; shift ;;
            --cleanup) CLEANUP=1; shift ;;
            --force-policy) FORCE_POLICY=1; shift ;;
            --self-test) SELF_TEST=1; shift ;;
            -h|--help) usage; exit 0 ;;
            --) shift; break ;;
            -*) die "unknown option: $1 (see --help)" ;;
            *) die "unexpected argument: $1 (see --help)" ;;
        esac
    done
    [ $# -eq 0 ] || die "unexpected argument: $1 (see --help)"

    if [ "$SELF_TEST" -eq 1 ]; then
        self_test
        exit 0
    fi

    resolve_defaults
    validate_args

    if [ "$PLAN" -eq 1 ]; then
        emit_plan
        exit 0
    fi
    if [ "$DRY" -eq 1 ]; then
        emit_dry_run
        exit 0
    fi
    if [ "$CLEANUP" -eq 1 ]; then
        cleanup_notes
        exit 0
    fi

    preflight
    if [ "$CONSOLE" -eq 1 ]; then
        say "console port 9443 requested; the on-box console is enabled by default on awnix"
    fi
    ensure_bucket
    ensure_role
    run_bib
    ensure_sg
    write_user_data
    if [ "$LAUNCH" -eq 1 ]; then
        launch
        cleanup_notes
    else
        finish
    fi
}

main "$@"
