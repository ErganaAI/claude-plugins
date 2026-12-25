type Comment = { email: string; text: string };

// An email names its author, not the row: with two comments by one author, a comment added above them takes
// the key, and the typed answer, of another.
export function Comments({ comments }: { comments: Comment[] }) {
  return (
    <ul>
      {comments.map((comment, index) => (
        <li key={`${comment.email}-${index}`}>{comment.text}<input /></li>
      ))}
    </ul>
  );
}
