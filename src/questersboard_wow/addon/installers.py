"""Install scripts for the add-on page (1.0.0.dev13): a Windows PowerShell script and a Mac Terminal script.

Each is made from [addon_page] when asked for, so it always fetches the same file as the Download button. It:
  1. finds WoW Forever's AddOns folder (the page's standard paths and a few common places), or asks for it;
  2. downloads the zip and stops unless its SHA-256 matches [addon_page] sha256;
  3. checks the zip holds the add-on's folder with its .toc file;
  4. moves an older copy of that folder aside (into the system's temporary folder) and puts the new one in.
It changes nothing else: the add-on's saved logs live in the game's WTF folder and are left alone. Nothing runs
unless the player runs the script; the page shows how and says it can be read first.
"""

from __future__ import annotations

import re

ADDON_FOLDER = "AdventureChronicler"
WINDOWS_NAME = "adventure_chronicler_install_windows.ps1"
MAC_NAME = "adventure_chronicler_install_mac.sh"

_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,39}")
_HEX = re.compile(r"[0-9a-f]{64}")


def ready(ap: dict) -> bool:
    """Whether the page can offer the scripts: a download address and its SHA-256 to check it against."""
    return bool(ap.get("enabled") and ap.get("download_url", "").startswith("https://")
                and _HEX.fullmatch(ap.get("sha256", "")))


def _values(ap: dict) -> dict:
    url = ap["download_url"]
    # [addon_page] download_url is already an https:// address with no quotes, spaces, backticks or
    # control characters (config.py); checked again here because it is put inside a script.
    if not url.startswith("https://") or any(c in url for c in " \"'`$<>\\;|&(){}") or any(ord(c) < 32 for c in url):
        raise ValueError("download_url can't go in a script")
    if not _HEX.fullmatch(ap["sha256"]):
        raise ValueError("sha256 must be 64 lowercase hex characters")
    version = ap.get("version", "").strip()
    if not _VERSION.fullmatch(version):
        version = "this version"
    name = re.sub(r"[^0-9A-Za-z .-]", "", ap.get("name") or "the add-on")[:60] or "the add-on"
    return {"url": url, "sha": ap["sha256"], "version": version, "name": name,
            "win": ap.get("addons_path_windows", ""), "mac": ap.get("addons_path_mac", "")}


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def windows(ap: dict) -> str:
    v = _values(ap)
    lines = WINDOWS_TEMPLATE.replace("@@URL@@", _ps_quote(v["url"])).replace("@@SHA@@", _ps_quote(v["sha"]))
    lines = lines.replace("@@VERSION@@", _ps_quote(v["version"])).replace("@@NAME@@", _ps_quote(v["name"]))
    lines = lines.replace("@@PATH@@", _ps_quote(v["win"])).replace("@@FOLDER@@", _ps_quote(ADDON_FOLDER))
    return lines.replace("\n", "\r\n")


def mac(ap: dict) -> str:
    v = _values(ap)
    lines = MAC_TEMPLATE.replace("@@URL@@", _sh_quote(v["url"])).replace("@@SHA@@", _sh_quote(v["sha"]))
    lines = lines.replace("@@VERSION@@", _sh_quote(v["version"])).replace("@@NAME@@", _sh_quote(v["name"]))
    lines = lines.replace("@@PATH@@", _sh_quote(v["mac"])).replace("@@FOLDER@@", _sh_quote(ADDON_FOLDER))
    return lines


WINDOWS_TEMPLATE = r"""# Installs @@NAME@@ into World of Warcraft Forever's AddOns folder.
# Made by the add-on page. Run it by right-clicking this file and choosing Run with PowerShell.
# It downloads the add-on, checks its SHA-256, and puts its folder into _forever_\Interface\AddOns.
# Nothing else is changed. Your saved logs (in the game's WTF folder) are left alone.
$ErrorActionPreference = 'Stop'
$Url = @@URL@@
$Sha256 = @@SHA@@
$Version = @@VERSION@@
$Name = @@NAME@@
$Standard = @@PATH@@
$Folder = @@FOLDER@@

function Done($msg) { Write-Host ''; Write-Host $msg; Write-Host ''; Read-Host 'Press Enter to close' | Out-Null; exit }

function AddOnsFrom($p) {
  # Accepts the World of Warcraft folder, its _forever_ folder, or the AddOns folder itself.
  if (-not $p) { return $null }
  $p = $p.Trim().Trim('"')
  if (-not (Test-Path -LiteralPath $p -PathType Container)) { return $null }
  $leaf = Split-Path -Leaf $p
  if ($leaf -ieq 'AddOns') { return $p }
  if ($leaf -ieq 'Interface') { return (Join-Path $p 'AddOns') }
  if ($leaf -ieq '_forever_') { return (Join-Path $p 'Interface\AddOns') }
  if (Test-Path -LiteralPath (Join-Path $p '_forever_') -PathType Container) { return (Join-Path $p '_forever_\Interface\AddOns') }
  return $null
}

Write-Host "$Name $Version installer"
Write-Host ''
if (Get-Process -Name 'Wow*' -ErrorAction SilentlyContinue) {
  Write-Host 'World of Warcraft is running. Close the game first, then press Enter.'
  Read-Host | Out-Null
}

$found = @()
$tries = @($Standard)
foreach ($d in (Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue)) {
  $r = $d.Root
  $tries += (Join-Path $r 'Program Files (x86)\World of Warcraft')
  $tries += (Join-Path $r 'Program Files\World of Warcraft')
  $tries += (Join-Path $r 'World of Warcraft')
  $tries += (Join-Path $r 'Games\World of Warcraft')
  $tries += (Join-Path $r 'Battle.net\World of Warcraft')
}
foreach ($t in $tries) {
  $a = AddOnsFrom $t
  if (-not $a -and $t -and (Split-Path -Leaf $t) -ieq 'AddOns') { $a = AddOnsFrom (Split-Path -Parent (Split-Path -Parent $t)) }
  if ($a -and ($found -notcontains $a)) { $found += $a }
}

$target = $null
if ($found.Count -eq 1) {
  $target = $found[0]
  Write-Host "Found the Forever AddOns folder: $target"
  $ok = Read-Host 'Install there? (y/n)'
  if ($ok -notmatch '^[yY]') { $target = $null }
} elseif ($found.Count -gt 1) {
  Write-Host 'Found more than one Forever AddOns folder:'
  for ($i = 0; $i -lt $found.Count; $i++) { Write-Host ("  {0}. {1}" -f ($i + 1), $found[$i]) }
  $pick = Read-Host 'Type the number to use (or press Enter to type a folder)'
  if ($pick -match '^\d+$' -and [int]$pick -ge 1 -and [int]$pick -le $found.Count) { $target = $found[[int]$pick - 1] }
}
while (-not $target) {
  Write-Host ''
  Write-Host 'Paste the World of Warcraft folder (the one with _forever_ inside), or the AddOns folder.'
  Write-Host 'To find it: Battle.net app, World of Warcraft, Forever, the gear next to Play, Show in Explorer.'
  $typed = Read-Host 'Folder (or press Enter to stop)'
  if (-not $typed) { Done 'Stopped. Nothing was changed.' }
  $target = AddOnsFrom $typed
  if (-not $target) { Write-Host "That isn't a World of Warcraft, _forever_ or AddOns folder." }
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("ac_install_" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$zip = Join-Path $tmp 'addon.zip'
try {
  Write-Host ''
  Write-Host "Downloading $Version ..."
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $ProgressPreference = 'SilentlyContinue'
  Invoke-WebRequest -Uri $Url -OutFile $zip -UseBasicParsing
  $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLower()
  if ($got -ne $Sha256) { Done "The download didn't match the SHA-256 on the add-on page, so nothing was installed. Try again later." }
  Write-Host 'SHA-256 matches the add-on page.'
  $out = Join-Path $tmp 'unzipped'
  Expand-Archive -LiteralPath $zip -DestinationPath $out
  $src = Join-Path $out $Folder
  if (-not (Test-Path -LiteralPath (Join-Path $src "$Folder.toc"))) { Done "The download doesn't hold the $Folder folder, so nothing was installed." }
  if (-not (Test-Path -LiteralPath $target)) { New-Item -ItemType Directory -Path $target -Force | Out-Null }
  $dest = Join-Path $target $Folder
  if (Test-Path -LiteralPath $dest) {
    $old = Join-Path ([System.IO.Path]::GetTempPath()) ("{0}_before_{1}" -f $Folder, (Get-Date -Format 'yyyyMMdd_HHmmss'))
    Move-Item -LiteralPath $dest -Destination $old
    Write-Host "Moved the older copy aside to $old"
  }
  Move-Item -LiteralPath $src -Destination $dest
  Done "Installed $Name $Version in $dest. Start the game, make sure it is ticked in AddOns on the character screen, and type /ac."
} catch {
  Done ("Something went wrong, so the install stopped: " + $_.Exception.Message)
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
"""

MAC_TEMPLATE = r"""#!/bin/bash
# Installs @@NAME@@ into World of Warcraft Forever's AddOns folder.
# Made by the add-on page. Run it in Terminal:  bash ~/Downloads/adventure_chronicler_install_mac.sh
# It downloads the add-on, checks its SHA-256, and puts its folder into _forever_/Interface/AddOns.
# Nothing else is changed. Your saved logs (in the game's WTF folder) are left alone.
set -u
URL=@@URL@@
SHA256=@@SHA@@
VERSION=@@VERSION@@
NAME=@@NAME@@
STANDARD=@@PATH@@
FOLDER=@@FOLDER@@

say() { printf '%s\n' "$*"; }
stop() { say ""; say "$*"; exit 1; }

addons_from() {
  # Accepts the World of Warcraft folder, its _forever_ folder, or the AddOns folder itself.
  local p="${1%/}"
  p="${p/#\~/$HOME}"
  [ -n "$p" ] && [ -d "$p" ] || return 1
  case "$(basename "$p")" in
    AddOns) printf '%s' "$p" ;;
    Interface) printf '%s' "$p/AddOns" ;;
    _forever_) printf '%s' "$p/Interface/AddOns" ;;
    *) [ -d "$p/_forever_" ] || return 1; printf '%s' "$p/_forever_/Interface/AddOns" ;;
  esac
}

say "$NAME $VERSION installer"
say ""
if pgrep -f "World of Warcraft" >/dev/null 2>&1; then
  say "World of Warcraft is running. Close the game first, then press Return."
  read -r _
fi

found=()
for t in "$STANDARD" "$(dirname "$(dirname "$STANDARD")")" "/Applications/World of Warcraft" \
         "$HOME/Applications/World of Warcraft" "/Users/Shared/World of Warcraft"; do
  a="$(addons_from "$t")" || continue
  dup=0
  for f in "${found[@]+"${found[@]}"}"; do [ "$f" = "$a" ] && dup=1; done
  [ $dup = 0 ] && found+=("$a")
done

target=""
if [ ${#found[@]} -eq 1 ]; then
  say "Found the Forever AddOns folder: ${found[0]}"
  read -r -p "Install there? (y/n) " ok
  case "$ok" in y|Y|yes|Yes) target="${found[0]}" ;; esac
elif [ ${#found[@]} -gt 1 ]; then
  say "Found more than one Forever AddOns folder:"
  i=1; for f in "${found[@]}"; do say "  $i. $f"; i=$((i + 1)); done
  read -r -p "Type the number to use (or press Return to type a folder) " pick
  if [[ "$pick" =~ ^[0-9]+$ ]] && [ "$pick" -ge 1 ] && [ "$pick" -le ${#found[@]} ]; then
    target="${found[$((pick - 1))]}"
  fi
fi
while [ -z "$target" ]; do
  say ""
  say "Drag the World of Warcraft folder (the one with _forever_ inside), or the AddOns folder, into this window,"
  say "then press Return. To find it: Battle.net app, World of Warcraft, Forever, the gear next to Play, Show in Finder."
  read -r -p "Folder (or press Return to stop) " typed
  [ -n "$typed" ] || stop "Stopped. Nothing was changed."
  typed="${typed%"${typed##*[![:space:]]}"}"
  typed="${typed//\\ / }"; typed="${typed#\'}"; typed="${typed%\'}"
  target="$(addons_from "$typed")" || { target=""; say "That isn't a World of Warcraft, _forever_ or AddOns folder."; }
done

tmp="$(mktemp -d "${TMPDIR:-/tmp}/ac_install.XXXXXX")" || stop "Couldn't make a temporary folder."
trap 'rm -rf "$tmp"' EXIT
say ""
say "Downloading $VERSION ..."
curl -fsSL --proto '=https' --max-time 120 -o "$tmp/addon.zip" "$URL" || stop "The download failed, so nothing was installed."
got="$(shasum -a 256 "$tmp/addon.zip" 2>/dev/null || sha256sum "$tmp/addon.zip")"
got="${got%% *}"
[ "$got" = "$SHA256" ] || stop "The download didn't match the SHA-256 on the add-on page, so nothing was installed. Try again later."
say "SHA-256 matches the add-on page."
mkdir "$tmp/unzipped" && unzip -q "$tmp/addon.zip" -d "$tmp/unzipped" || stop "Couldn't unzip the download, so nothing was installed."
[ -f "$tmp/unzipped/$FOLDER/$FOLDER.toc" ] || stop "The download doesn't hold the $FOLDER folder, so nothing was installed."
mkdir -p "$target" || stop "Couldn't make $target."
dest="$target/$FOLDER"
if [ -e "$dest" ]; then
  old="${TMPDIR:-/tmp}/${FOLDER}_before_$(date +%Y%m%d_%H%M%S)"
  mv "$dest" "$old" || stop "Couldn't move the older copy aside, so nothing was installed."
  say "Moved the older copy aside to $old"
fi
mv "$tmp/unzipped/$FOLDER" "$dest" || stop "Couldn't put the new copy in place."
say ""
say "Installed $NAME $VERSION in $dest. Start the game, make sure it is ticked in AddOns on the character screen, and type /ac."
"""
