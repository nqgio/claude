// NQ Assistant bridge for NinjaTrader 8.
//
// Add this indicator to a 1-minute NQ or MNQ chart. It passes that chart's candles and trades to
// NQ Assistant on this computer (127.0.0.1) and does nothing else. It has no access to accounts.
//
// Install: copy this file to Documents\NinjaTrader 8\bin\Custom\Indicators, open the NinjaScript
// Editor in NinjaTrader and press F5 to compile.
#region Using declarations
using System;
using System.Collections.Generic;
using System.ComponentModel.DataAnnotations;
using System.Globalization;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript;
#endregion

namespace NinjaTrader.NinjaScript.Indicators
{
    public class NqaBridge : Indicator
    {
        private struct Trade { public double Ts, Price; public long Size; }

        private const int MaxTrades = 3000000, DropTrades = 1000000;
        private static readonly DateTime Epoch = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        private readonly object gate = new object();          // guards the fields below
        private readonly List<string> bars = new List<string>();
        private readonly List<Trade> trades = new List<Trade>();
        private long dropped;                                 // trades removed from the front of the list
        private double tradesFrom = double.MaxValue, lastTs;
        private bool ready, pricesConnected = true;

        private volatile bool stopping;
        private AutoResetEvent wake;
        private Thread worker;
        private TcpClient client;
        private string instrument;

        [NinjaScriptProperty]
        [Range(1024, 65535)]
        [Display(Name = "Port", Description = "Must match the bridge port in NQ Assistant's settings",
                 GroupName = "NQ Assistant", Order = 1)]
        public int Port { get; set; }

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "NqaBridge";
                Description = "Sends this chart's candles and trades to NQ Assistant. Reads prices only.";
                Calculate = Calculate.OnBarClose;
                IsOverlay = true;
                IsSuspendedWhileInactive = false;             // keep sending when the chart is hidden
                Port = 8788;
            }
            else if (State == State.Realtime)
            {
                if (BarsPeriod.BarsPeriodType != BarsPeriodType.Minute || BarsPeriod.Value != 1)
                {
                    Print("NqaBridge needs a 1-minute chart. Nothing is being sent.");
                    return;
                }
                instrument = Instrument.FullName;
                lock (gate) tradesFrom = Seconds(DateTime.UtcNow);
                wake = new AutoResetEvent(false);
                worker = new Thread(Work) { IsBackground = true, Name = "NqaBridge" };
                worker.Start();
            }
            else if (State == State.Terminated)
            {
                stopping = true;
                if (wake != null) wake.Set();
                TcpClient c = client;
                if (c != null) c.Close();
            }
        }

        protected override void OnBarUpdate()
        {
            // NinjaTrader stamps a candle with its closing time; the app uses the opening time.
            string line = "{\"t\":\"bar\",\"ts\":" + N(Seconds(ToUtc(Time[0])) - 60, "F0")
                + ",\"o\":" + N(Open[0]) + ",\"h\":" + N(High[0]) + ",\"l\":" + N(Low[0])
                + ",\"c\":" + N(Close[0]) + ",\"v\":" + N(Volume[0], "F0") + "}\n";
            lock (gate)
            {
                bars.Add(line);
                // The first candle to close live is complete, and every later trade is in the list.
                if (State == State.Realtime) ready = true;
            }
        }

        protected override void OnMarketData(MarketDataEventArgs e)
        {
            if (e.MarketDataType != MarketDataType.Last || worker == null) return;
            lock (gate)
            {
                // Distinct, rising times let the app say exactly where it stopped after a break.
                double ts = Math.Max(Seconds(ToUtc(e.Time)), lastTs + 0.000001);
                lastTs = ts;
                trades.Add(new Trade { Ts = ts, Price = e.Price, Size = e.Volume });
                if (trades.Count > MaxTrades)
                {
                    trades.RemoveRange(0, DropTrades);
                    dropped += DropTrades;
                    tradesFrom = trades[0].Ts;
                }
            }
            wake.Set();
        }

        protected override void OnConnectionStatusUpdate(ConnectionStatusEventArgs e)
        {
            lock (gate) pricesConnected = e.PriceStatus == ConnectionStatus.Connected;
        }

        private static double Seconds(DateTime utc) { return (utc - Epoch).TotalSeconds; }

        /// Always a decimal point, whatever number format Windows is set to.
        private static string N(double x, string format = "0.########")
        {
            return x.ToString(format, CultureInfo.InvariantCulture);
        }

        private static DateTime ToUtc(DateTime t)
        {
            return TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(t, DateTimeKind.Unspecified),
                                                 Core.Globals.GeneralOptions.TimeZoneInfo);
        }

        // ---------------------------------------------------------------- background thread
        private void Work()
        {
            while (!stopping)
            {
                bool go;
                lock (gate) go = ready;
                if (go)
                {
                    try { Talk(); }
                    catch (Exception) { }                     // the app is closed or restarting
                    finally { if (client != null) client.Close(); }
                }
                if (!stopping) Thread.Sleep(1000);
            }
        }

        private void Talk()
        {
            client = new TcpClient { NoDelay = true, SendTimeout = 10000 };
            client.Connect("127.0.0.1", Port);
            NetworkStream net = client.GetStream();
            StringBuilder text = new StringBuilder();
            text.Append("{\"t\":\"hello\",\"instrument\":\"").Append(instrument).Append("\"}\n");
            lock (gate)
            {
                foreach (string b in bars) text.Append(b);
                text.Append("{\"t\":\"bars_done\",\"ticks_from\":").Append(N(tradesFrom, "F6")).Append("}\n");
            }
            Send(net, text);

            // The app answers with the time of the last trade it already has.
            string answer = new StreamReader(net, Encoding.ASCII).ReadLine();
            if (answer == null) return;
            int at = answer.IndexOf("\"after\":", StringComparison.Ordinal) + 8;
            double after = double.Parse(answer.Substring(at).Trim(' ', '}'), CultureInfo.InvariantCulture);
            long next;
            lock (gate)
            {
                int i = trades.Count;
                while (i > 0 && trades[i - 1].Ts > after + 0.0000005) i--;
                next = dropped + i;
                text.Append(after >= tradesFrom ? "{\"t\":\"resumed\",\"ok\":true}\n"
                                                : "{\"t\":\"resumed\",\"ok\":false}\n");
            }

            DateTime beat = DateTime.MinValue;
            while (!stopping)
            {
                lock (gate)
                {
                    int i = (int)Math.Max(0, next - dropped);
                    int end = Math.Min(trades.Count, i + 20000);
                    for (; i < end; i++)
                        text.Append("{\"t\":\"tick\",\"ts\":").Append(N(trades[i].Ts, "F6"))
                            .Append(",\"p\":").Append(N(trades[i].Price))
                            .Append(",\"s\":").Append(N(trades[i].Size, "F0")).Append("}\n");
                    next = dropped + i;
                    if (pricesConnected && (DateTime.UtcNow - beat).TotalSeconds >= 1)
                    {
                        text.Append("{\"t\":\"hb\"}\n");
                        beat = DateTime.UtcNow;
                    }
                }
                if (text.Length > 0) Send(net, text);
                else wake.WaitOne(250);
            }
        }

        private static void Send(NetworkStream net, StringBuilder text)
        {
            byte[] raw = Encoding.ASCII.GetBytes(text.ToString());
            net.Write(raw, 0, raw.Length);
            text.Clear();
        }
    }
}
