import { useEffect, useMemo, useState } from "react";

type User = { name: string };
type HTMLBoxElement = { width: number };

export function WrittenWhileRendering({ checked }: { checked: boolean }) {
  const [input, setInput] = useState<HTMLInputElement | null>(null);
  if (input) input.checked = checked;
  return <input ref={setInput} type="checkbox" />;
}

export function WrittenInAMemo({ checked }: { checked: boolean }) {
  const [input, setInput] = useState<HTMLInputElement | null>(null);
  useMemo(() => { if (input) input.checked = checked; }, [checked, input]);
  return <input ref={setInput} type="checkbox" />;
}

export function StateObject() {
  const [user] = useState<User | null>(null);
  useEffect(() => { if (user) user.name = "a"; }, [user]);
  return <p>{user?.name}</p>;
}

export function ObjectNamedLikeAnElement() {
  const [box] = useState<HTMLBoxElement | null>(null);
  useEffect(() => { if (box) box.width = 1; }, [box]);
  return <p>{box?.width}</p>;
}

export function ElementOrObject() {
  const [held] = useState<HTMLInputElement | User | null>(null);
  useEffect(() => { if (held) held.name = "a"; }, [held]);
  return <p>{held?.name}</p>;
}

export function Untyped() {
  const [held] = useState(null);
  useEffect(() => { if (held) held.name = "a"; }, [held]);
  return <p>{held}</p>;
}

export function ListOfElements() {
  const [held] = useState<HTMLInputElement[]>([]);
  useEffect(() => { held[0] = document.createElement("input"); }, [held]);
  return <p>{held.length}</p>;
}

export function PropBesideTheElement({ user }: { user: User }) {
  const [input, setInput] = useState<HTMLInputElement | null>(null);
  useEffect(() => {
    if (!input) return;
    input.checked = true;
    user.name = "a";
  }, [input, user]);
  return <input ref={setInput} type="checkbox" />;
}
