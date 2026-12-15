export function Article({ html }: { html: string }) {
  return (
    <article
      className="[&_p]:mb-4 [&_p]:text-gray-700 [&_a]:underline"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
