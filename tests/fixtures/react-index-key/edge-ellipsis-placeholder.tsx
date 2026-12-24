// The generated page list's ellipsis placeholder carries no data; real page items key by number.
type Page = number | "ellipsis";

export function Pager({ pages }: { pages: Page[] }) {
  return (
    <nav>
      {pages.map((page, index) =>
        page === "ellipsis" ? (
          <span key={`ellipsis-${index}`}>...</span>
        ) : (
          <a key={page} href={`?page=${page}`}>{page}</a>
        )
      )}
    </nav>
  );
}
