"""NT8-LAPTOP-SCRIPTS: static + (where PowerShell exists) functional checks of the laptop package deploy/laptop/nt8/.

Always: every file present, ASCII only (Windows PowerShell 5.1 misreads BOM-less UTF-8), task XMLs well formed with the
resilience settings, every task points at a shipped script, no secret material, and the login script never logs a
secret variable. With ``pwsh`` on PATH (GitHub's ubuntu runners have it; set ``PWSH`` to override): every .ps1 parses,
and the pure functions (allow-list, money parsing, equity query, live-state staleness, confirm-dialog matching) behave.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.dom.minidom
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "deploy" / "laptop" / "nt8"
NINJA = PKG / "ninja"
SCRIPTS = ["nt8-common.ps1", "nt8-accounts.ps1", "nt8-equity.ps1", "nt8-login.ps1", "nt8-bridge.ps1", "nt8-exec.ps1",
           "nt8-ensure.ps1", "nt8-confirm-watch.ps1", "nt8-popup-watch.ps1"]
TASKS = ["JTA-NT8-Ensure", "JTA-NT8-Bridge", "JTA-NT8-Exec", "JTA-NT8-ConfirmWatch", "JTA-NT8-PopupWatch"]
PWSH = os.environ.get("PWSH") or shutil.which("pwsh")
needs_pwsh = pytest.mark.skipif(not PWSH, reason="pwsh not installed (GitHub ubuntu runners have it)")


def _all_files():
    return [p for p in PKG.rglob("*") if p.is_file()]


def test_package_layout():
    for s in SCRIPTS:
        assert (NINJA / s).is_file(), s
    for f in ("install.ps1", "rollback.ps1", "README.md", "ninja/nt8-accounts.json", "addon/JtaEquityWriter.cs"):
        assert (PKG / f).is_file(), f
    for t in TASKS:
        assert (PKG / "tasks" / f"{t}.xml").is_file(), t


def test_ascii_only():
    for p in _all_files():
        if p.suffix in (".ps1", ".json", ".xml", ".cs"):
            bad = [i for i, b in enumerate(p.read_bytes()) if b > 127]
            assert not bad, f"{p.relative_to(PKG)} has non-ASCII bytes at {bad[:5]}"


def test_account_allow_list_is_sim101_and_1753042_with_no_limits():
    import json
    cfg = json.loads((NINJA / "nt8-accounts.json").read_text())
    assert cfg["accounts"] == {"Sim101": {}, "1753042": {}}


@pytest.mark.parametrize("task", TASKS)
def test_task_xml_resilience_settings(task):
    raw = (PKG / "tasks" / f"{task}.xml").read_text()
    dom = xml.dom.minidom.parseString(raw.replace('encoding="UTF-16"', 'encoding="UTF-8"'))

    def val(tag):
        return dom.getElementsByTagName(tag)[0].firstChild.nodeValue

    assert val("DisallowStartIfOnBatteries") == "false" and val("StopIfGoingOnBatteries") == "false"
    assert val("MultipleInstancesPolicy") == "IgnoreNew"
    assert int(val("Count")) >= 99 and val("Interval") == "PT1M"          # RestartOnFailure
    assert dom.getElementsByTagName("LogonTrigger") and dom.getElementsByTagName("TimeTrigger")
    assert val("ExecutionTimeLimit") == ("PT14M" if task == "JTA-NT8-Ensure" else "PT0S")
    for ph in ("__USER_SID__", "__USER_ID__", "__START__", "__NINJA_DIR__"):
        assert ph in raw, ph
    script = re.search(r'__NINJA_DIR__\\\\?(nt8-[a-z-]+\.ps1)', raw).group(1)
    assert (NINJA / script).is_file()


def test_no_secret_material_in_the_package():
    pat = re.compile(r"(?i)(password|token|secret)\s*[:=]\s*['\"][^'\"$]{6,}['\"]")
    for p in _all_files():
        assert not pat.search(p.read_text(errors="ignore")), p
    assert not list(PKG.rglob("*.xml.cred")) and not list(PKG.rglob("nt8-cred.xml"))


def test_login_script_never_logs_or_writes_a_secret():
    src = (NINJA / "nt8-login.ps1").read_text()
    for line in src.splitlines():
        for stmt in re.split(r"[;{}]", line):   # each statement on its own: passing $pw to Set-FieldValue is fine
            if re.search(r"Write-JtaLog|Set-Content|Add-Content|Set-LiveState|Set-NeedsHuman|Write-Host|Write-Output",
                         stmt):
                assert not re.search(r"\$(pw|code|cred)\b(?!\.UserName)", stmt), line
    assert "Import-Clixml" in src and "GetNetworkCredential" in src
    assert "$pw = $null" in src and "$code = $null" in src


@needs_pwsh
def test_every_script_parses():
    script = (
        "$bad=0; Get-ChildItem -Recurse -Filter *.ps1 '%s' | ForEach-Object { $t=$null;$e=$null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$t,[ref]$e); "
        "if($e.Count){$bad++; $e | ForEach-Object { '{0}:{1}: {2}' -f $_.Extent.File,$_.Extent.StartLineNumber,$_.Message }} }; "
        "exit $bad").replace("%s", str(PKG))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                       timeout=120, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


FUNCTIONAL = r"""
$ErrorActionPreference = 'Stop'
. (Join-Path $env:T_NINJA 'nt8-common.ps1')
. (Join-Path $env:T_NINJA 'nt8-accounts.ps1')
. (Join-Path $env:T_NINJA 'nt8-equity.ps1')
function Check($name, $cond) { if (-not $cond) { throw "FAILED: $name" } ; "ok $name" }
# allow-list (operator 2026-11-30: accounts only, MARKET allowed, no qty/instrument limits)
$m = '{"id":"a","action":"PLACE","account":"1753042","instrument":"ES 12-26","side":"BUY","qty":3,"type":"MARKET"}' | ConvertFrom-Json
Check 'live MARKET qty3 ES allowed' ($null -eq (Test-RequestAllowed $m '1753042'))
Check 'Sim101 allowed' ($null -eq (Test-RequestAllowed $m 'Sim101'))
Check 'unknown account refused' ((Test-RequestAllowed $m 'X1') -match 'not in the allow-list')
$bad = '{"id":"b","action":"FLATTEN"}' | ConvertFrom-Json
Check 'unknown action refused' ((Test-RequestAllowed $bad 'Sim101') -match 'unsupported action')
Check 'live accounts' ((@(Get-LiveAccounts) -join ',') -eq '1753042')
# missing config falls back to Sim101 only
$script:AcctCfgPath = Join-Path $env:T_NINJA 'missing.json'
Check 'fallback Sim101 only' ((@(Get-AllowedAccounts) -join ',') -eq 'Sim101')
Check 'fallback refuses live' ((Test-RequestAllowed $m '1753042') -match 'not in the allow-list')
# money parsing + equity query (null stays null; invariant culture)
Check 'money $' ((ConvertTo-Money '$51,234.50') -eq 51234.5)
Check 'money negative' ((ConvertTo-Money '(1,000.25)') -eq -1000.25)
Check 'money empty' ($null -eq (ConvertTo-Money ''))
Check 'money junk' ($null -eq (ConvertTo-Money 'n/a'))
Check 'eq query' ((Get-EquityQuery @{ cash = 1000.5; net_liq = $null; buying_power = 250; source = 'grid' }) -eq '&cash=1000.5&buying_power=250&equity_source=grid')
Check 'eq query none' ((Get-EquityQuery $null) -eq '')
# AddOn files (NT8-VM-BALANCE-READER): fresh files read, a stale one ignored, another account's never crosses
$ed = Join-Path $env:T_NINJA 'eqtest'; New-Item -ItemType Directory -Force $ed | Out-Null
Set-Content (Join-Path $ed 'Sim101_CashValue.txt') '100000'
Set-Content (Join-Path $ed 'Sim101_NetLiquidation.txt') '101250.5'
Set-Content (Join-Path $ed 'Sim101_BuyingPower.txt') '400000'
Set-Content (Join-Path $ed 'Sim1010_NetLiquidation.txt') '7'
$v = Get-EquityFromFiles 'Sim101' -source 'addon' -dir $ed
Check 'addon net_liq' ($v.net_liq -eq 101250.5 -and $v.cash -eq 100000 -and $v.buying_power -eq 400000 -and $v.source -eq 'addon')
Check 'addon query' ((Get-EquityQuery $v) -eq '&cash=100000&net_liq=101250.5&buying_power=400000&equity_source=addon')
(Get-Item (Join-Path $ed 'Sim101_NetLiquidation.txt')).LastWriteTime = (Get-Date).AddMinutes(-10)
$v = Get-EquityFromFiles 'Sim101' -source 'addon' -dir $ed
Check 'stale file ignored' ($null -eq $v.net_liq -and $v.cash -eq 100000)
Get-ChildItem $ed -Filter 'Sim101_*' | ForEach-Object { $_.LastWriteTime = (Get-Date).AddMinutes(-10) }
Check 'all stale -> null' ($null -eq (Get-EquityFromFiles 'Sim101' -source 'addon' -dir $ed))
# live state + staleness
Set-LiveState 'connected' 'test' $null
Check 'live state read' ((Get-LiveState) -eq 'connected')
(Get-Item $script:LiveStateFile).LastWriteTime = (Get-Date).AddHours(-2)
Check 'live state stale' ((Get-LiveState) -eq 'stale')
Set-LiveState 'bogus' 'test' $null
Check 'live state unknown' ((Get-LiveState) -eq 'unknown')
# confirm-dialog matching (extracted from nt8-confirm-watch.ps1 without running its loop)
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $env:T_NINJA 'nt8-confirm-watch.ps1'), [ref]$null, [ref]$null)
$fn = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-DialogMatch' }, $true) | Select-Object -First 1
Invoke-Expression $fn.Extent.Text
$lim = '{"id":"J1-TP","action":"PLACE","account":"1753042","instrument":"MES 12-26","side":"SELL","qty":1,"type":"LIMIT","limit":6100.25,"stop":0}' | ConvertFrom-Json
$mkt = '{"id":"J1-E","action":"PLACE","account":"1753042","instrument":"MES 12-26","side":"BUY","qty":2,"type":"MARKET","limit":0,"stop":0}' | ConvertFrom-Json
Check 'limit dialog matches' (Test-DialogMatch 'Sell 1 MES 12-26 Limit @ 6100.25 to account 1753042' $lim)
Check 'limit wrong price' (-not (Test-DialogMatch 'Sell 1 MES 12-26 Limit @ 6100.50 to account 1753042' $lim))
Check 'limit wrong side' (-not (Test-DialogMatch 'Buy 1 MES 12-26 Limit @ 6100.25 to account 1753042' $lim))
Check 'market matches' (Test-DialogMatch 'Buy 2 MES 12-26 Market to account 1753042' $mkt)
Check 'market wrong qty' (-not (Test-DialogMatch 'Buy 3 MES 12-26 Market to account 1753042' $mkt))
Check 'wrong instrument' (-not (Test-DialogMatch 'Buy 2 ES 12-26 Market to account 1753042' $mkt))
"""


@needs_pwsh
def test_pure_functions(tmp_path):
    root = tmp_path / "broker"
    shutil.copytree(NINJA, root / "ninja")
    env = dict(os.environ, T_NINJA=str(root / "ninja"), USERPROFILE=str(tmp_path), COMPUTERNAME="TESTPC")
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", FUNCTIONAL], capture_output=True,
                       text=True, timeout=120, env=env, check=False)
    assert r.returncode == 0 and "FAILED" not in r.stdout, r.stdout + r.stderr
    assert r.stdout.count("ok ") >= 20, r.stdout


def test_login_never_fills_a_google_page_with_the_nt8_credential():
    """Operator spec 2026-11-30: the credential is NinjaTrader's own login; Google pages -> needs_human."""
    src = (NINJA / "nt8-login.ps1").read_text()
    step = src[src.index("function Invoke-NT8LoginStep"):]
    assert step.index("Test-NT8OwnWindow") < step.index("Invoke-PasswordStep")
    assert "Invoke-UserStep" not in src
    own = src[src.index("function Test-NT8OwnWindow"):src.index("function Invoke-NT8LoginStep")]
    assert "ProcessId -eq $p.Id" in own and "Google" in own


def test_equity_addon_is_read_only_and_writes_what_the_reader_reads():
    """NT8-VM-BALANCE-READER: the AddOn reads NT8's own account values and never touches orders."""
    cs = (PKG / "addon" / "JtaEquityWriter.cs").read_text()
    for item in ("AccountItem.CashValue", "AccountItem.NetLiquidation", "AccountItem.BuyingPower"):
        assert item in cs
    for verb in (r"CreateOrder", r"\.Submit\(", r"\.Cancel\(", r"\.Change\(", r"Flatten", r"CancelAllOrders"):
        assert not re.search(verb, cs), verb
    assert '"jta-equity"' in cs and "ConnectionStatus.Connected" in cs
    for name in ("CashValue", "NetLiquidation", "BuyingPower"):     # file names nt8-equity.ps1 matches
        assert f'"{name}"' in cs
    eq = (NINJA / "nt8-equity.ps1").read_text()
    assert "Get-EquityFromFiles $acct 'jta-equity' 'addon'" in eq
    assert "JtaEquityWriter.cs" in (PKG / "install.ps1").read_text()
    assert "JtaEquityWriter.cs.addon" in (PKG / "rollback.ps1").read_text()
