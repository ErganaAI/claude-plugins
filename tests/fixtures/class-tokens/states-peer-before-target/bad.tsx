export function Subscribe() {
  return (
    <label className="block">
      <span className="hidden text-sm text-red-600 peer-invalid:block">Enter a valid email.</span>
      <input
        type="email"
        required
        className="peer w-full rounded-md border border-gray-300 px-3 py-2"
      />
    </label>
  );
}
