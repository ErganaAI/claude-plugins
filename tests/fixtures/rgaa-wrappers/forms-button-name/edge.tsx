import { TraceIcon, TraceLine, TraceText } from "./trace";

export default function Case({ file, line }: { file: string; line: number }) {
  return (
    <a href={`#${file}:${line}`}>
      <TraceLine>
        <TraceIcon>
          <TraceText>{`${file}:${line}`}</TraceText>
        </TraceIcon>
      </TraceLine>
    </a>
  );
}
