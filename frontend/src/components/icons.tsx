import type { SVGProps } from "react";

const paths: Record<string, string> = {
  overview: "M3 13h8V3H3v10zm10 8h8V11h-8v10zM3 21h8v-6H3v6zm10-18v6h8V3h-8z",
  pr: "M6 3a3 3 0 0 1 1 5.83v6.34A3 3 0 1 1 5 15.17V8.83A3 3 0 0 1 6 3zm12 12.17V9a2 2 0 0 0-2-2h-3l2 2-1.4 1.4L9.2 6 13.6 1.6 15 3l-2 2h3a4 4 0 0 1 4 4v6.17a3 3 0 1 1-2 0z",
  deploy: "M12 2l4 4h-3v7h-2V6H8l4-4zM4 14h4v2H6v4h12v-4h-2v-2h4v8H4v-8z",
  observe: "M3 3v18h18v-2H5V3H3zm4 12l3-4 3 3 5-7 1.6 1.2-6.4 9-3-3-1.6 2.2L7 15z",
  incident: "M12 2L1 21h22L12 2zm0 4.5L19.5 19h-15L12 6.5zM11 10v4h2v-4h-2zm0 6v2h2v-2h-2z",
  architecture: "M10 3H4v6h2v4h5v2H9v6h6v-6h-2v-2h5V9h2V3h-6v6h2v2H8V9h2V3zM6 5h2v2H6V5zm10 0h2v2h-2V5zm-5 12h2v2h-2v-2z",
  knowledge: "M4 4a2 2 0 0 1 2-2h12v16H6a2 2 0 0 0 0 4h14v-2H6V4zm4 2v2h8V6H8zm0 4v2h6v-2H8z",
  assistant: "M12 2a9 9 0 0 0-7.8 13.5L3 21l5.6-1.2A9 9 0 1 0 12 2zm-4 9h2v2H8v-2zm3 0h2v2h-2v-2zm3 0h2v2h-2v-2z",
  quality: "M9 16.2L4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z",
  integrations: "M7 7h4V3h2v4h4v2h-2v3a5 5 0 0 1-4 4.9V21h-2v-4.1A5 5 0 0 1 5 12V9H3V7h4zm0 2v3a3 3 0 0 0 6 0V9H7z",
  settings: "M19.4 13a7.5 7.5 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7.6 7.6 0 0 0-1.7-1L15 3h-4l-.3 2.9a7.6 7.6 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.5 7.5 0 0 0 0 2l-2.1 1.6 2 3.5 2.5-1a7.6 7.6 0 0 0 1.7 1L11 21h4l.3-2.9a7.6 7.6 0 0 0 1.7-1l2.5 1 2-3.5-2.1-1.6zM13 15a3 3 0 1 1 0-6 3 3 0 0 1 0 6z",
  sun: "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM11 1h2v3h-2V1zm0 19h2v3h-2v-3zM1 11h3v2H1v-2zm19 0h3v2h-3v-2zM4.2 2.8l2.1 2.1-1.4 1.4-2.1-2.1 1.4-1.4zm14.9 14.9 2.1 2.1-1.4 1.4-2.1-2.1 1.4-1.4zM2.8 19.8l2.1-2.1 1.4 1.4-2.1 2.1-1.4-1.4zM17.7 4.9l2.1-2.1 1.4 1.4-2.1 2.1-1.4-1.4z",
  moon: "M12.5 2a9.5 9.5 0 1 0 9.5 11.5A7.5 7.5 0 0 1 12.5 2z",
  shield: "M12 2l8 3v6c0 5-3.4 9.7-8 11-4.6-1.3-8-6-8-11V5l8-3z",
  doc: "M6 2h9l5 5v15H6V2zm8 1.5V8h4.5L14 3.5zM8 12h8v2H8v-2zm0 4h8v2H8v-2z",
  bolt: "M13 2L3 14h7l-1 8 10-12h-7l1-8z",
  git: "M21.6 11.3 12.7 2.4a1.4 1.4 0 0 0-2 0L8.9 4.2l2.3 2.3a1.6 1.6 0 0 1 2.1 2.1l2.2 2.2a1.6 1.6 0 1 1-1 1L12.4 9.7v5.5a1.6 1.6 0 1 1-1.3 0V9.6a1.6 1.6 0 0 1-.9-2.2L8 5.2 2.4 10.7a1.4 1.4 0 0 0 0 2l8.9 8.9a1.4 1.4 0 0 0 2 0l8.3-8.3a1.4 1.4 0 0 0 0-2z",
  logout: "M10 3H4v18h6v-2H6V5h4V3zm6.6 4.6L15.2 9l2 2H9v2h8.2l-2 2 1.4 1.4L21 12l-4.4-4.4z",
  send: "M2 21l21-9L2 3v7l15 2-15 2v7z",
  pause: "M6 4h4v16H6V4zm8 0h4v16h-4V4z",
  tasks: "M3 5h2v2H3V5zm4 0h14v2H7V5zM3 11h2v2H3v-2zm4 0h14v2H7v-2zm-4 6h2v2H3v-2zm4 0h14v2H7v-2z",
  plus: "M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6V5z",
  check: "M9 16.2L4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4L9 16.2z",
  refresh: "M17.7 6.3A8 8 0 1 0 20 12h-2a6 6 0 1 1-1.8-4.2L13 11h7V4l-2.3 2.3z",
};

export function Icon({ name, ...props }: { name: keyof typeof paths | string } & SVGProps<SVGSVGElement>) {
  return <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" {...props}><path d={paths[name] ?? paths.doc} /></svg>;
}
