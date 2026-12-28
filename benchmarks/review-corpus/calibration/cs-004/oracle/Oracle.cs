using Orders;

public static class Oracle
{
    public static void Main()
    {
        var service = new OrderService();
        var first = service.Submit("key-1", "A-100");
        service.Submit("key-1", "A-100");
        if (service.Count != 1)
        {
            throw new InvalidOperationException("an immediate repeat creates an order");
        }

        service.Complete(first.Id);
        service.Submit("key-1", "A-100");
        if (service.Count != 1)
        {
            Invariant.Violated("one-order-per-request-key", $"{service.Count} orders for one request key");
        }
    }
}
