#!/usr/bin/env bash
# rika-agent setup wizard
set -euo pipefail

R="\033[0;31m" G="\033[0;32m" Y="\033[0;33m" B="\033[0;34m"
C="\033[0;36m" W="\033[1;37m" D="\033[2m" NC="\033[0m"
OK="${G}✓${NC}" ERR="${R}✗${NC}" WARN="${Y}!${NC}" NFO="${C}→${NC}"

say()  { echo -e "  $*"; }
ok()   { echo -e "  ${OK} $*"; }
err()  { echo -e "  ${ERR} ${R}$*${NC}"; }
warn() { echo -e "  ${WARN} ${Y}$*${NC}"; }
info() { echo -e "  ${NFO} ${D}$*${NC}"; }
hr()   { echo -e "  ${D}──────────────────────────────────────${NC}"; }
ask()  { echo -en "  ${B}?${NC} $1 "; }

header() { echo ""; echo -e "  ${W}$*${NC}"; hr; }

check_cmd()   { command -v "$1" &>/dev/null; }
require_cmd() {
    if ! check_cmd "$1"; then
        err "$1 is required but not installed."
        exit 1
    fi
}

# ── Provider helpers ──────────────────────────────────────────────────────────
# Each entry: id|label|key env var|where to get a key
CONFIGURED=()
PROVIDERS=(
    "gemini|Gemini|GEMINI_API_KEY|aistudio.google.com"
    "groq|Groq|GROQ_API_KEY|console.groq.com"
    "openrouter|OpenRouter|OPENROUTER_API_KEY|openrouter.ai"
    "openai|OpenAI|OPENAI_API_KEY|platform.openai.com"
    "anthropic|Anthropic (Claude)|ANTHROPIC_API_KEY|console.anthropic.com"
    "nvidia|NVIDIA NIM|NVIDIA_API_KEY|build.nvidia.com"
    "vercel|Vercel AI Gateway|VERCEL_API_KEY|vercel.com/ai"
)

# Replace or add KEY="value" in .env without leaving duplicates.
set_env() {
    local key="$1" val="$2" tmp
    tmp=$(mktemp)
    { grep -v "^${key}=" .env 2>/dev/null || true; } > "$tmp"
    printf '%s="%s"\n' "$key" "$val" >> "$tmp"
    mv "$tmp" .env
    chmod 600 .env
}

unset_env() {
    local tmp
    tmp=$(mktemp)
    { grep -v "^${1}=" .env 2>/dev/null || true; } > "$tmp"
    mv "$tmp" .env
    chmod 600 .env
}

# Accept only http(s) URLs with no spaces or quotes (the value goes into .env).
valid_url() { [[ "$1" =~ ^https?://[^[:space:]\"\'\\]+$ ]]; }

configure_provider() {
    local id="$1" label="$2" keyvar="$3" site="$4" key url urlvar model modelvar
    urlvar="$(echo "$id" | tr '[:lower:]' '[:upper:]')_BASE_URL"
    modelvar="$(echo "$id" | tr '[:lower:]' '[:upper:]')_MODEL"
    echo ""
    say "${W}${label}${NC}  (key from ${site})"
    ask "API key (Enter to skip the key):"; read -rs key; echo ""
    if [ -n "$key" ]; then
        set_env "$keyvar" "$key"
        [ "$id" = "vercel" ] && set_env "VERCEL" "1"
        ok "Key saved"
    else
        info "No key set"
    fi
    if [ -n "$key" ]; then CONFIGURED+=("$id"); fi
    while true; do
        ask "Model name (leave empty for the default model):"; read -r model
        if [ -z "$model" ]; then
            unset_env "$modelvar"
            info "Using the default model"
            break
        elif [[ "$model" =~ ^[A-Za-z0-9._:/@+-]+$ ]]; then
            set_env "$modelvar" "$model"
            ok "Model set: $model"
            break
        else
            warn "Model names use letters, digits and . _ : / @ + - only. Try again, or leave empty."
        fi
    done
    while true; do
        ask "Custom endpoint URL (leave empty for the default endpoint):"; read -r url
        if [ -z "$url" ]; then
            unset_env "$urlvar"
            info "Using the default endpoint"
            break
        elif valid_url "$url"; then
            set_env "$urlvar" "${url%/}"
            ok "Endpoint set: ${url%/}"
            break
        else
            warn "Not a valid http(s) URL (no spaces or quotes). Try again, or leave empty."
        fi
    done
}

provider_menu() {
    local choice entry more i
    while true; do
        echo ""
        say "Which provider do you want to configure?"
        i=1
        for entry in "${PROVIDERS[@]}"; do
            IFS='|' read -r _ label _ _ <<< "$entry"
            say "  ${W}${i}${NC}) ${label}"
            i=$((i + 1))
        done
        ask "Number [1-${#PROVIDERS[@]}]:"; read -r choice
        if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "${#PROVIDERS[@]}" ]; then
            entry="${PROVIDERS[$((choice - 1))]}"
            IFS='|' read -r pid plabel pkeyvar psite <<< "$entry"
            configure_provider "$pid" "$plabel" "$pkeyvar" "$psite"
        else
            warn "Please enter a number from 1 to ${#PROVIDERS[@]}."
            continue
        fi
        ask "Add another provider? [y/N]:"; read -r more
        [[ "$more" =~ ^[Yy]$ ]] || break
    done
    choose_priority
}

# Ask in which order providers are tried (only when 2+ got a key in this run).
choose_priority() {
    local order p e found ok_all clean picked
    [ "${#CONFIGURED[@]}" -ge 2 ] || return 0
    while true; do
        echo ""
        say "Provider order: the first one is tried first, the next ones are fallbacks."
        say "  Configured now: ${CONFIGURED[*]}"
        ask "Order, comma separated (Enter to keep the default order):"; read -r order
        if [ -z "$order" ]; then
            unset_env "PROVIDER_PRIORITY"
            info "Using the default order"
            return 0
        fi
        clean="${order// /}"
        ok_all=true
        IFS=',' read -ra picked <<< "$clean"
        for p in "${picked[@]}"; do
            found=false
            for e in "${PROVIDERS[@]}"; do [ "${e%%|*}" = "$p" ] && found=true; done
            $found || ok_all=false
        done
        if $ok_all; then
            set_env "PROVIDER_PRIORITY" "$clean"
            ok "Order set: $clean"
            return 0
        fi
        warn "Use provider ids such as groq, gemini, openai. Try again."
    done
}

clear
echo ""
echo -e "  ${C}╔════════════════════════════════════╗${NC}"
echo -e "  ${C}║         rika-agent    setup        ║${NC}"
echo -e "  ${C}╚════════════════════════════════════╝${NC}"
echo ""

# ── Requirements ──────────────────────────────────────────────────────────────
header "Checking requirements"
require_cmd python3

PY=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
MAJ=$(echo "$PY" | cut -d. -f1); MIN=$(echo "$PY" | cut -d. -f2)
[[ "$MAJ" -lt 3 || ( "$MAJ" -eq 3 && "$MIN" -lt 12 ) ]] && { err "Python 3.12+ required. Got $PY"; exit 1; }
ok "Python $PY"
if check_cmd git; then ok "git"; else warn "git not found (optional)"; fi
DOCKER_OK=false
if check_cmd docker && docker info &>/dev/null; then
    DOCKER_OK=true
    ok "Docker (available for sandbox level 2)"
else
    info "Docker not found or not running"
fi

# ── Virtualenv ─────────────────────────────────────────────────────────────────
header "Python environment"
if [ ! -d ".venv" ]; then
    info "Creating .venv..."
    python3 -m venv .venv && ok "Created .venv"
else
    ok ".venv already exists"
fi
# shellcheck source=/dev/null
source .venv/bin/activate
info "Installing dependencies..."
pip install --quiet --upgrade pip
pip install --quiet -r requirements.txt
ok "Dependencies installed"

# ── .env ──────────────────────────────────────────────────────────────────────
header "Configuration — .env"
SKIP_ENV=0
if [ -f ".env" ]; then
    warn ".env already exists."
    ask "Reconfigure it? [y/N]"; read -r RE
    [[ "$RE" =~ ^[Yy]$ ]] || SKIP_ENV=1
fi

if [ "$SKIP_ENV" -eq 0 ]; then
    echo ""
    say "Get a bot token from ${C}@BotFather${NC} on Telegram:"
    say "  /newbot → follow prompts → copy the token"
    echo ""
    ask "Telegram bot token:"; read -r BOT_TOKEN
    [[ -z "$BOT_TOKEN" ]] && { err "Token required."; exit 1; }

    echo ""
    say "Your Telegram user ID (message ${C}@userinfobot${NC} to find it):"
    ask "Your Telegram ID (required, the bot will not start without it):"; read -r OWNER_ID
    [[ -z "$OWNER_ID" ]] && warn "No owner ID set. The bot will refuse to start. Add OWNER_USER_ID to .env (or RIKA_ALLOW_OPEN=1 for local development only)."

    echo ""
    say "Give your agent a name (optional, press Enter for Rika)"
    say "  Examples: rika, aria, rei, cipher, lain"
    ask "Agent name:"; read -r AGENT_NAME

    ENC_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')

    {
        echo "TELEGRAM_BOT_TOKEN=\"$BOT_TOKEN\""
        echo "BOT_ENCRYPTION_KEY=\"$ENC_KEY\""
        echo "DATABASE_PATH=./data/rk.db"
        [ -n "$OWNER_ID" ]    && echo "OWNER_USER_ID=\"$OWNER_ID\""
        [ -n "$AGENT_NAME" ]  && echo "AGENT_NAME=\"$AGENT_NAME\""
        echo "LOG_LEVEL=info"
    } > .env
    ok ".env created (encryption key auto-generated)"

    echo ""
    header "Optional: Postgres backend"
    say "By default rika uses SQLite. Set a POSTGRES_URL to use Postgres instead."
    say "Required for Vercel / Railway / Render deployments."
    echo ""
    ask "Postgres URL (Enter to skip):"; read -r PGURL
    if [ -n "$PGURL" ]; then
        echo "POSTGRES_URL=\"$PGURL\"" >> .env
        info "Installing asyncpg..."
        pip install --quiet asyncpg
        ok "Postgres configured"
    else
        info "Using SQLite (default)"
    fi
fi

# ── Providers ─────────────────────────────────────────────────────────────────
header "AI providers"
say "Pick a provider, enter its key and an optional custom endpoint (for a proxy or"
say "a self-hosted compatible server). You can add more providers, or use /addkey later."
touch .env
chmod 600 .env
ask "Configure a provider now? [Y/n]:"; read -r DO_PROV
[[ "$DO_PROV" =~ ^[Nn]$ ]] || provider_menu


# ── soul.md ───────────────────────────────────────────────────────────────────
header "Agent identity — soul.md"
if [ ! -f "soul.md" ]; then
    cp soul.md.template soul.md
    ok "soul.md created from template"
    say "Edit ${C}soul.md${NC} to customise the agent's personality."
else
    ok "soul.md exists"
fi

# ── Sandbox level ─────────────────────────────────────────────────────────────
header "Code execution sandbox"
say "Controls how safely the agent runs Python code."
say ""
say "  ${W}Level 0${NC} — RestrictedPython   — in-process, no file/network access"
say "  ${W}Level 1${NC} — Process + ulimit   — real Python, resource-limited   ${G}(recommended)${NC}"
say "  ${W}Level 2${NC} — Docker             — full isolation, max security     ${C}(best if Docker available)${NC}"
echo ""

BEST_LEVEL=0
if $DOCKER_OK; then
    BEST_LEVEL=2
    say "  Docker is available — ${C}Level 2 recommended${NC}"
elif python3 -c "import platform; exit(0 if platform.system() in ('Linux','Darwin') else 1)" 2>/dev/null; then
    BEST_LEVEL=1
    say "  Linux/macOS detected — ${C}Level 1 recommended${NC}"
else
    say "  Windows detected — ${C}Level 0 recommended${NC}"
fi
echo ""
ask "Sandbox level [0/1/2, Enter for $BEST_LEVEL]:"; read -r SB_INPUT
SB_LEVEL="${SB_INPUT:-$BEST_LEVEL}"
[[ "$SB_LEVEL" =~ ^[012]$ ]] || SB_LEVEL="$BEST_LEVEL"

python3 - <<PYEOF
import json, os
path = "config.json"
c = json.load(open(path)) if os.path.exists(path) else {}
c["sandbox_level"] = $SB_LEVEL
json.dump(c, open(path, "w"), indent=2)
print(f"  sandbox_level set to $SB_LEVEL")
PYEOF
ok "Sandbox level $SB_LEVEL configured"

if [ "$SB_LEVEL" -eq 2 ] && $DOCKER_OK; then
    info "Pre-pulling Docker image python:3.12-slim..."
    if docker pull python:3.12-slim -q; then
        ok "Docker image ready"
    else
        warn "Docker pull failed — will pull on first run"
    fi
fi

# ── G4F (optional) ────────────────────────────────────────────────────────────
header "Free providers — G4F (optional)"
say "G4F provides free access to GPT-4, Claude etc. via reverse-engineered APIs."
warn "G4F is unstable and may break without notice. Use as a last-resort fallback."
echo ""
ask "Install and enable G4F? [y/N]:"; read -r G4F_EN
if [[ "$G4F_EN" =~ ^[Yy]$ ]]; then
    info "Installing g4f..."
    pip install --quiet g4f
    python3 - <<PYEOF
import json, os
c = json.load(open("config.json")) if os.path.exists("config.json") else {}
c["g4f_enabled"] = True
json.dump(c, open("config.json", "w"), indent=2)
PYEOF
    ok "G4F installed and enabled"
else
    info "G4F skipped"
fi

# ── Database ──────────────────────────────────────────────────────────────────
header "Database"
mkdir -p data
info "Running migrations..."
python3 -m src.db.migrate && ok "Database ready"

# ── Workspace ─────────────────────────────────────────────────────────────────
header "Agent workspace"
WORKSPACE_DEFAULT="$HOME/.rika/shared"
ask "Workspace path [${WORKSPACE_DEFAULT}]:"; read -r WS_INPUT
WORKSPACE="${WS_INPUT:-$WORKSPACE_DEFAULT}"
mkdir -p "$WORKSPACE"
ok "Workspace: $WORKSPACE"

# Write workspace path to config.json
python3 - <<PYEOF
import json, os
c = json.load(open("config.json")) if os.path.exists("config.json") else {}
c["workspace_path"] = "$WORKSPACE"
json.dump(c, open("config.json", "w"), indent=2)
PYEOF

# ── Done ──────────────────────────────────────────────────────────────────────
echo ""
echo -e "  ${G}╔══════════════════════════════════════════╗${NC}"
echo -e "  ${G}║            Setup complete!               ║${NC}"
echo -e "  ${G}╚══════════════════════════════════════════╝${NC}"
echo ""
say "Start the bot:"
say "  ${C}bash scripts/start.sh${NC}"
echo ""
say "With Docker:"
say "  ${C}docker compose up -d${NC}"
echo ""
say "Add more API keys any time:"
say "  ${C}/addkey groq:\"gsk_...\"${NC}"
say "  ${C}/addkey nvidia:\"nvapi-...\"${NC}"
say "  ${C}/addkey openai:\"sk-...\"${NC}"
say "  ${C}/addkey anthropic:\"sk-ant-...\"${NC}"
echo ""
