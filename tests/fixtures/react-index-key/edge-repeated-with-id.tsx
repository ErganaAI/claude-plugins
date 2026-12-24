// A list repeated on purpose (a looping carousel): the index only tells copies of one item apart.
type Product = { handle: string; title: string };

export function Carousel({ products }: { products: Product[] }) {
  const looped = [...products, ...products, ...products];
  return (
    <ul>
      {looped.map((product, i) => (
        <li key={`${product.handle}${i}`}>{product.title}</li>
      ))}
    </ul>
  );
}
