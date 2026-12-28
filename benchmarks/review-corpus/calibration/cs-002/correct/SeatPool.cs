namespace Seats;

/// <summary>Seats of one event that can be held and released.</summary>
public sealed class SeatPool
{
    private readonly HashSet<string> _held = new();

    /// <summary>Create a pool with the given number of seats.</summary>
    public SeatPool(int capacity)
    {
        if (capacity <= 0)
        {
            throw new ArgumentOutOfRangeException(nameof(capacity));
        }

        Capacity = capacity;
        Free = capacity;
    }

    /// <summary>All seats of the event.</summary>
    public int Capacity { get; }

    /// <summary>Seats that nobody holds.</summary>
    public int Free { get; private set; }

    /// <summary>Hold one seat for the ticket; false when none is left or the ticket has one.</summary>
    public bool TryHold(string ticketId)
    {
        if (Free == 0 || !_held.Add(ticketId))
        {
            return false;
        }

        Free--;
        return true;
    }

    /// <summary>Release the seat of the ticket.</summary>
    public void Release(string ticketId)
    {
        if (_held.Remove(ticketId))
        {
            Free++;
        }
    }
}
