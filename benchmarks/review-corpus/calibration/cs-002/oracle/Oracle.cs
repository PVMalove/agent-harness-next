using Seats;

public static class Oracle
{
    public static void Main()
    {
        var pool = new SeatPool(2);
        pool.TryHold("t1");
        pool.Release("t1");
        if (pool.Free != 2)
        {
            throw new InvalidOperationException("a single release does not work");
        }

        pool.Release("t1");
        if (pool.Free != 2)
        {
            Invariant.Violated("free-matches-held", $"free is {pool.Free} of {pool.Capacity}");
        }
    }
}
