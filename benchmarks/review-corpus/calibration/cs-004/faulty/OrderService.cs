namespace Orders;

/// <summary>An order of the shop.</summary>
public sealed class Order
{
    /// <summary>Create an open order.</summary>
    public Order(int id, string article)
    {
        Id = id;
        Article = article;
    }

    /// <summary>The number of the order.</summary>
    public int Id { get; }

    /// <summary>The ordered article.</summary>
    public string Article { get; }

    /// <summary>True after the order has been delivered.</summary>
    public bool Completed { get; set; }
}

/// <summary>Creates orders; a client repeats a request with the same key after a timeout.</summary>
public sealed class OrderService
{
    private readonly Dictionary<string, Order> _byRequestKey = new();
    private readonly List<Order> _orders = new();

    /// <summary>The number of created orders.</summary>
    public int Count => _orders.Count;

    /// <summary>Create the order of a request, or return the one it has already created.</summary>
    public Order Submit(string requestKey, string article)
    {
        if (_byRequestKey.TryGetValue(requestKey, out var known) && !known.Completed)
        {
            return known;
        }

        var order = new Order(_orders.Count + 1, article);
        _orders.Add(order);
        _byRequestKey[requestKey] = order;
        return order;
    }

    /// <summary>Mark the order as delivered.</summary>
    public void Complete(int orderId)
    {
        _orders.Single(order => order.Id == orderId).Completed = true;
    }
}
