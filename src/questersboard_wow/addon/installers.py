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
# It shows its questions and the result in small windows, and keeps a log of what it did in
# %TEMP%\adventure_chronicler_install.log in case something goes wrong.
$Url = @@URL@@
$Sha256 = @@SHA@@
$Version = @@VERSION@@
$Name = @@NAME@@
$Standard = @@PATH@@
$Folder = @@FOLDER@@
$Title = "$Name $Version installer"
$LogFile = Join-Path ([System.IO.Path]::GetTempPath()) 'adventure_chronicler_install.log'
$Gui = $false
$Owner = $null
try {
  Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
  $Owner = New-Object System.Windows.Forms.Form
  $Owner.TopMost = $true      # keeps each small window in front of the PowerShell window
  $Gui = $true
} catch { }

function Say($msg) { Write-Host $msg; try { Add-Content -LiteralPath $LogFile -Value $msg } catch { } }

function Popup($msg, $icon) {
  if ($Gui) {
    [void][System.Windows.Forms.MessageBox]::Show($Owner, $msg, $Title, 'OK', $icon)
  } else { Read-Host 'Press Enter to close' | Out-Null }
}

function Ask($msg) {
  if ($Gui) { return ([System.Windows.Forms.MessageBox]::Show($Owner, $msg, $Title, 'YesNo', 'Question') -eq 'Yes') }
  return ((Read-Host "$msg (y/n)") -match '^[yY]')
}

function Finish($msg, $icon) { Say ''; Say $msg; Popup $msg $icon; exit }

function AddOnsFrom($p) {
  # Accepts the World of Warcraft folder, its _forever_ folder, or the AddOns folder itself.
  if (-not $p) { return $null }
  $p = ([string]$p).Trim().Trim('"').TrimEnd('\')
  try { if (-not (Test-Path -LiteralPath $p -PathType Container)) { return $null } } catch { return $null }
  $leaf = Split-Path -Leaf $p
  if ($leaf -ieq 'AddOns') { return $p }
  if ($leaf -ieq 'Interface') { return "$p\AddOns" }
  if ($leaf -ieq '_forever_') { return "$p\Interface\AddOns" }
  if (Test-Path -LiteralPath "$p\_forever_" -PathType Container) { return "$p\_forever_\Interface\AddOns" }
  return $null
}

function PickFolder() {
  if (-not $Gui) {
    $typed = Read-Host 'Paste the World of Warcraft folder (the one with _forever_ inside), or press Enter to stop'
    return $typed
  }
  $d = New-Object System.Windows.Forms.FolderBrowserDialog
  $d.Description = 'Choose the World of Warcraft folder (the one with _forever_ inside), or its AddOns folder.'
  $d.ShowNewFolderButton = $false
  if ($d.ShowDialog($Owner) -eq 'OK') { return $d.SelectedPath }
  return $null
}

$tmp = $null
try {
  Set-Content -LiteralPath $LogFile -Value "$Title  $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ErrorAction SilentlyContinue
  Say $Title
  Say "PowerShell $($PSVersionTable.PSVersion)"
  if (Get-Process -Name 'Wow*' -ErrorAction SilentlyContinue) {
    Popup 'World of Warcraft is running. Close the game, then press OK.' 'Warning'
  }

  $roots = @()
  try {
    $roots = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady } |
      ForEach-Object { $_.RootDirectory.FullName.TrimEnd('\') }
  } catch { $roots = @('C:') }
  $tries = @($Standard)
  foreach ($r in $roots) {
    foreach ($sub in @('Program Files (x86)\World of Warcraft', 'Program Files\World of Warcraft', 'World of Warcraft',
                       'Games\World of Warcraft', 'Battle.net\World of Warcraft', 'Blizzard\World of Warcraft')) {
      $tries += "$r\$sub"
    }
  }
  $found = @()
  foreach ($t in $tries) {
    $a = AddOnsFrom $t
    if (-not $a -and $t -and (Split-Path -Leaf $t) -ieq 'AddOns') {
      $forever = Split-Path -Parent (Split-Path -Parent $t)
      if ($forever) { $a = AddOnsFrom $forever }
    }
    if ($a -and ($found -notcontains $a)) { $found += $a }
  }
  Say ("Looked in {0} places; found {1}." -f $tries.Count, $found.Count)

  $target = $null
  foreach ($f in $found) {
    if (Ask "Install $Name $Version here?`n`n$f") { $target = $f; break }
  }
  while (-not $target) {
    if (-not (Ask "Couldn't find the Forever AddOns folder by itself.`n`nChoose the World of Warcraft folder now? (Battle.net app: World of Warcraft, Forever, the gear next to Play, Show in Explorer.)")) {
      Finish 'Stopped. Nothing was changed.' 'Information'
    }
    $picked = PickFolder
    if (-not $picked) { Finish 'Stopped. Nothing was changed.' 'Information' }
    $target = AddOnsFrom $picked
    if (-not $target) { Popup "That isn't a World of Warcraft, _forever_ or AddOns folder:`n`n$picked" 'Warning' }
  }
  Say "Installing into $target"

  $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("ac_install_" + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp -ErrorAction Stop | Out-Null
  $zip = Join-Path $tmp 'addon.zip'
  Say "Downloading $Version ..."
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $ProgressPreference = 'SilentlyContinue'
  Invoke-WebRequest -Uri $Url -OutFile $zip -UseBasicParsing -ErrorAction Stop
  $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip -ErrorAction Stop).Hash.ToLower()
  if ($got -ne $Sha256) { Finish "The download didn't match the SHA-256 on the add-on page, so nothing was installed. Try again later." 'Error' }
  Say 'SHA-256 matches the add-on page.'
  $out = Join-Path $tmp 'unzipped'
  Expand-Archive -LiteralPath $zip -DestinationPath $out -ErrorAction Stop
  $src = Join-Path $out $Folder
  if (-not (Test-Path -LiteralPath (Join-Path $src "$Folder.toc"))) { Finish "The download doesn't hold the $Folder folder, so nothing was installed." 'Error' }
  if (-not (Test-Path -LiteralPath $target)) { New-Item -ItemType Directory -Path $target -Force -ErrorAction Stop | Out-Null }
  $dest = Join-Path $target $Folder
  $moved = ''
  if (Test-Path -LiteralPath $dest) {
    $old = Join-Path ([System.IO.Path]::GetTempPath()) ("{0}_before_{1}" -f $Folder, (Get-Date -Format 'yyyyMMdd_HHmmss'))
    Move-Item -LiteralPath $dest -Destination $old -ErrorAction Stop
    Say "Moved the older copy aside to $old"
    $moved = "`n`nThe older copy was moved to $old"
  }
  Move-Item -LiteralPath $src -Destination $dest -ErrorAction Stop
  Finish "Installed $Name $Version in`n$dest$moved`n`nStart the game, make sure it is ticked in AddOns on the character screen, and type /ac." 'Information'
} catch {
  Finish ("Something went wrong, so the install stopped:`n`n" + $_.Exception.Message + "`n`nWhat it did is in $LogFile") 'Error'
} finally {
  if ($tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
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
