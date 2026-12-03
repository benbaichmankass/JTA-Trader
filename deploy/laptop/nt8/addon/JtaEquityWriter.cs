// JtaEquityWriter.cs - NinjaScript AddOn (NT8-VM-BALANCE-READER). ASCII only.
// Every 30 s writes, for each CONNECTED NT8 account, its own balance read
//   Account.Get(AccountItem.CashValue / NetLiquidation / BuyingPower, Currency.UsDollar)
// to <NT8 user dir>\jta-equity\<account>_CashValue.txt, _NetLiquidation.txt, _BuyingPower.txt (one number, invariant
// culture). nt8-equity.ps1 (Get-EquityFromFiles) reads them, ignores files older than 3 minutes, and the bridge poll
// sends them to the VM, where they are the sizing balance (nt8_bridge.db::nt8_equity). READ ONLY: it never places,
// changes or cancels anything. A disconnected account is skipped, so its files go stale and the VM refuses that
// account per trade rather than sizing off an old number. Installed by install.ps1 into bin\Custom\AddOns; NT8
// compiles it (NinjaScript Editor F5, or the next NT8 start).
#region Using declarations
using System;
using System.Globalization;
using System.IO;
using System.Linq;
using NinjaTrader.Cbi;
#endregion

namespace NinjaTrader.NinjaScript.AddOns
{
    public class JtaEquityWriter : NinjaTrader.NinjaScript.AddOnBase
    {
        private System.Threading.Timer timer;
        private string outDir;
        private readonly object gate = new object();

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "JtaEquityWriter";
                Description = "Writes each connected account's cash / net liquidation / buying power for the JTA bridge (read only).";
            }
            else if (State == State.Configure || State == State.Active)
            {
                lock (gate)
                {
                    if (timer != null) return;
                    outDir = Path.Combine(NinjaTrader.Core.Globals.UserDataDir, "jta-equity");
                    timer = new System.Threading.Timer(_ => WriteAll(), null, 5000, 30000);
                }
            }
            else if (State == State.Terminated)
            {
                lock (gate)
                {
                    if (timer != null) { timer.Dispose(); timer = null; }
                }
            }
        }

        private void WriteAll()
        {
            try
            {
                Directory.CreateDirectory(outDir);
                Account[] accounts;
                lock (Account.All) accounts = Account.All.ToArray();
                foreach (Account a in accounts)
                {
                    try
                    {
                        if (a == null || a.ConnectionStatus != ConnectionStatus.Connected) continue;
                        double cash = a.Get(AccountItem.CashValue, Currency.UsDollar);
                        double netLiq = a.Get(AccountItem.NetLiquidation, Currency.UsDollar);
                        double bp = a.Get(AccountItem.BuyingPower, Currency.UsDollar);
                        if (cash == 0 && netLiq == 0 && bp == 0) continue;   // not populated yet: write nothing, never 0
                        WriteValue(a.Name, "CashValue", cash);
                        WriteValue(a.Name, "NetLiquidation", netLiq);
                        WriteValue(a.Name, "BuyingPower", bp);
                    }
                    catch (Exception ex) { NinjaTrader.Code.Output.Process("JtaEquityWriter " + (a == null ? "?" : a.Name) + ": " + ex.Message, PrintTo.OutputTab1); }
                }
            }
            catch (Exception ex) { NinjaTrader.Code.Output.Process("JtaEquityWriter: " + ex.Message, PrintTo.OutputTab1); }
        }

        private void WriteValue(string account, string item, double v)
        {
            if (double.IsNaN(v) || double.IsInfinity(v)) return;
            string safe = new string(account.Select(ch => Path.GetInvalidFileNameChars().Contains(ch) ? '_' : ch).ToArray());
            string path = Path.Combine(outDir, safe + "_" + item + ".txt");
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, v.ToString("0.##", CultureInfo.InvariantCulture));
            if (File.Exists(path)) File.Replace(tmp, path, null);
            else File.Move(tmp, path);
        }
    }
}
