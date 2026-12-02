import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles/globals.css";
import "./styles/tokens.css";
import "./styles/shell.css";
import "./styles/chat.css";
import "./styles/files-ide.css";
import "./styles/board.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
