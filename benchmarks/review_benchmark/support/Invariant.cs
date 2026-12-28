/// <summary>Report a broken invariant: call Violated when the check fails.</summary>
public static class Invariant
{
    /// <summary>Print the marker line and end the process with code 10.</summary>
    public static void Violated(string invariantId, string message)
    {
        System.Console.WriteLine($"INVARIANT-VIOLATED: {invariantId}: {message}");
        System.Console.Out.Flush();
        System.Environment.Exit(10);
    }
}
