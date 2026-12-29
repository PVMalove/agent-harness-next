using Rooms;

public static class Oracle
{
    public static void Main()
    {
        var day = new DateTime(2026, 1, 15);
        var calendar = new RoomCalendar();
        calendar.TryAdd(new Booking(day.AddHours(9), day.AddHours(10)));
        if (calendar.TryAdd(new Booking(day.AddHours(9.5), day.AddHours(9.75))))
        {
            throw new InvalidOperationException("an inner booking is accepted");
        }

        if (!calendar.TryAdd(new Booking(day.AddHours(10), day.AddHours(11))))
        {
            Invariant.Violated("adjacent-bookings-allowed", "10:00-11:00 is refused after 09:00-10:00");
        }
    }
}
