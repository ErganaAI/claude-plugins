export function Article({ html }: { html: string }) {
  return (
    <article
      className="[&_p]:mb-4 [&p]:text-gray-700 [&:is(.lead)p]:text-lg"
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
