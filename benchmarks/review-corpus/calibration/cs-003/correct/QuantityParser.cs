using System.Globalization;

namespace Import;

/// <summary>One line of an import file: an article and its quantity.</summary>
public sealed record StockLine(string Article, int Quantity);

/// <summary>Reads stock lines like "A-100;25".</summary>
public static class QuantityParser
{
    /// <summary>Parse one line of the file.</summary>
    public static StockLine Parse(string line)
    {
        var parts = line.Split(';');
        if (parts.Length != 2 || string.IsNullOrWhiteSpace(parts[0]))
        {
            throw new FormatException($"expected article;quantity, got: {line}");
        }

        return new StockLine(parts[0].Trim(), ParseQuantity(parts[1]));
    }

    private static int ParseQuantity(string text)
    {
        if (!int.TryParse(text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var quantity))
        {
            throw new FormatException($"the quantity is not a whole number: {text}");
        }

        return quantity;
    }
}
