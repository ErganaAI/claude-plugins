export default function Case() {
  return (
    <div onClick={(e) => e.stopPropagation()}>
      <a href="/bookings/42">Booking with Anna</a>
    </div>
  );
}
