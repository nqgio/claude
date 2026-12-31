// Stand-ins for the few NinjaTrader types the bridge uses, so its logic can run without
// NinjaTrader. This does not prove that the file compiles inside NinjaTrader itself.
using System;
using System.Globalization;
using System.Threading;

namespace NinjaTrader.Core
{
    public class Options { public TimeZoneInfo TimeZoneInfo = TimeZoneInfo.FindSystemTimeZoneById("America/New_York"); }
    public static class Globals { public static Options GeneralOptions = new Options(); }
}
namespace NinjaTrader.Cbi
{
    public enum ConnectionStatus { Connected, Disconnected }
    public class ConnectionStatusEventArgs { public ConnectionStatus PriceStatus; }
    public class Instrument { public string FullName = "MNQ 03-27"; }
}
namespace NinjaTrader.Data
{
    public enum MarketDataType { Ask, Bid, Last }
    public enum BarsPeriodType { Tick, Minute }
    public class BarsPeriod { public BarsPeriodType BarsPeriodType = BarsPeriodType.Minute; public int Value = 1; }
    public class MarketDataEventArgs { public MarketDataType MarketDataType; public double Price; public long Volume; public DateTime Time; }
}
namespace NinjaTrader.NinjaScript
{
    public enum State { SetDefaults, Historical, Realtime, Terminated }
    public enum Calculate { OnBarClose, OnEachTick }
    public class NinjaScriptPropertyAttribute : Attribute { }
}
namespace NinjaTrader.NinjaScript.Indicators
{
    using NinjaTrader.Cbi; using NinjaTrader.Data;
    public abstract class Indicator
    {
        public State State; public string Name, Description; public Calculate Calculate;
        public bool IsOverlay, IsSuspendedWhileInactive;
        public BarsPeriod BarsPeriod = new BarsPeriod(); public Instrument Instrument = new Instrument();
        public DateTime[] Time = new DateTime[1];
        public double[] Open = new double[1], High = new double[1], Low = new double[1], Close = new double[1], Volume = new double[1];
        protected abstract void OnStateChange();
        protected abstract void OnBarUpdate();
        protected abstract void OnMarketData(MarketDataEventArgs e);
        protected abstract void OnConnectionStatusUpdate(ConnectionStatusEventArgs e);
        protected void Print(object o) { Console.WriteLine(o); }

        public void To(State s) { State = s; OnStateChange(); }
        public void Bar(DateTime close, double o, double h, double l, double c, double v)
        { Time[0] = close; Open[0] = o; High[0] = h; Low[0] = l; Close[0] = c; Volume[0] = v; OnBarUpdate(); }
        public void Last(DateTime t, double p, long s)
        { OnMarketData(new MarketDataEventArgs { MarketDataType = MarketDataType.Last, Price = p, Volume = s, Time = t }); }
    }
}
public static class Demo
{
    // Commands on standard input: "bar <time> o h l c v", "live", "last <time> price size", "quit"
    public static void Main(string[] a)
    {
        var x = new NinjaTrader.NinjaScript.Indicators.NqaBridge();
        x.To(NinjaTrader.NinjaScript.State.SetDefaults);
        x.Port = int.Parse(a[0]);
        x.To(NinjaTrader.NinjaScript.State.Historical);
        Func<string, double> n = s => double.Parse(s, CultureInfo.InvariantCulture);
        string line;
        while ((line = Console.ReadLine()) != null && line != "quit")
        {
            string[] w = line.Split(' ');
            if (w[0] == "live") x.To(NinjaTrader.NinjaScript.State.Realtime);
            else
            {
                var t = DateTime.Parse(w[1], CultureInfo.InvariantCulture);
                if (w[0] == "bar") x.Bar(t, n(w[2]), n(w[3]), n(w[4]), n(w[5]), n(w[6]));
                else x.Last(t, n(w[2]), (long)n(w[3]));
            }
        }
        x.To(NinjaTrader.NinjaScript.State.Terminated);
    }
}
