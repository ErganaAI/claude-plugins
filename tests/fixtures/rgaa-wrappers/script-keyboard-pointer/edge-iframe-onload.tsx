import { useState } from "react";

export default function Case() {
  const [loaded, setLoaded] = useState(false);
  return (
    <iframe
      src="/charts/deliveries.html"
      title="Deliveries chart"
      className={loaded ? "opacity-100" : "opacity-0"}
      onLoad={() => setLoaded(true)}
    />
  );
}
