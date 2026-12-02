import { useState } from "react";
import Editor from "@monaco-editor/react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type Mode = "preview" | "source";

type Props = {
  text: string;
  title?: string;
};

export function MarkdownViewer({ text, title }: Props) {
  const [mode, setMode] = useState<Mode>("preview");

  return (
    <div className="md-viewer">
      <div className="md-toolbar" role="toolbar" aria-label="Markdown 视图">
        <span className="md-toolbar-title">{title || "Markdown"}</span>
        <div className="md-mode-toggle">
          <button
            type="button"
            className={mode === "preview" ? "active" : ""}
            onClick={() => setMode("preview")}
          >
            预览
          </button>
          <button
            type="button"
            className={mode === "source" ? "active" : ""}
            onClick={() => setMode("source")}
          >
            源码
          </button>
        </div>
      </div>
      {mode === "preview" ? (
        <div className="md-preview">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{text || ""}</ReactMarkdown>
        </div>
      ) : (
        <div className="md-source">
          <Editor
            height="100%"
            theme="vs"
            language="markdown"
            value={text || ""}
            options={{
              readOnly: true,
              minimap: { enabled: false },
              wordWrap: "on",
              fontSize: 13,
              lineNumbers: "on",
              scrollBeyondLastLine: false,
              renderLineHighlight: "none",
              domReadOnly: true,
              unicodeHighlight: {
                ambiguousCharacters: false,
                invisibleCharacters: false,
              },
            }}
          />
        </div>
      )}
    </div>
  );
}
