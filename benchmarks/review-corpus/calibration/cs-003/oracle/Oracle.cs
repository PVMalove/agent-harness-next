using Import;

public static class Oracle
{
    public static void Main()
    {
        if (QuantityParser.Parse("A-100;25").Quantity != 25 || QuantityParser.Parse("A-100;0").Quantity != 0)
        {
            throw new InvalidOperationException("a valid quantity is read wrongly");
        }

        StockLine line;
        try
        {
            line = QuantityParser.Parse("A-100;12x");
        }
        catch (FormatException)
        {
            return;
        }

        Invariant.Violated("invalid-quantity-rejected", $"quantity '12x' is read as {line.Quantity}");
    }
}
