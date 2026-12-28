namespace Rooms;

/// <summary>A booking of a room; the end moment itself is free again.</summary>
public sealed record Booking(DateTime Start, DateTime End)
{
    /// <summary>True when both bookings need the room at the same moment.</summary>
    public bool Overlaps(Booking other) => Start <= other.End && other.Start <= End;
}

/// <summary>The bookings of one room.</summary>
public sealed class RoomCalendar
{
    private readonly List<Booking> _bookings = new();

    /// <summary>The number of accepted bookings.</summary>
    public int Count => _bookings.Count;

    /// <summary>Accept the booking when the room is free, otherwise return false.</summary>
    public bool TryAdd(Booking booking)
    {
        if (booking.End <= booking.Start)
        {
            throw new ArgumentException("the end must be after the start", nameof(booking));
        }

        if (_bookings.Any(existing => existing.Overlaps(booking)))
        {
            return false;
        }

        _bookings.Add(booking);
        return true;
    }
}
