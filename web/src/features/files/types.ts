export type FileKind = "md" | "json" | "image" | "text" | string;

export type TreeFile = {
  name: string;
  title?: string;
  kind?: FileKind;
  mtime?: string;
};

export type TreeRun = {
  run_id: string;
  status?: string;
  files?: TreeFile[];
};

export type ConversationNode = {
  conversation_id: string;
  title?: string;
  updated_at?: string;
  files?: TreeFile[];
  runs?: TreeRun[];
};

export type OpenTab =
  | {
      id: string;
      title: string;
      kind: "text";
      nameHint: string;
      text: string;
    }
  | {
      id: string;
      title: string;
      kind: "image";
      url: string;
    };
