import type { MetadataRoute } from "next";

// Lets Vero be installed as an app (phone home screen, desktop window), and appear in the
// phone's share sheet. Shared things only fill in a new message: nothing is sent until you
// press Send. The share is received by the service worker (public/sw.js).
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "Vero",
    short_name: "Vero",
    description: "Your self-hosted personal AI assistant",
    start_url: "/",
    scope: "/",
    display: "standalone",
    background_color: "#060814",
    theme_color: "#060814",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    // Long-press the app icon: straight to a hands-free call (one tap to start it).
    shortcuts: [
      {
        name: "Call Vero",
        short_name: "Call",
        description: "A hands-free voice call with Vero",
        url: "/?call=1",
        icons: [{ src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
      },
    ],
    share_target: {
      action: "/share-target",
      method: "POST",
      enctype: "multipart/form-data",
      params: {
        title: "title",
        text: "text",
        url: "url",
        // The same kinds of file the composer takes (the server checks them again).
        files: [
          {
            name: "files",
            accept: [
              "image/png", "image/jpeg", "image/gif", "image/webp",
              "application/pdf",
              "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              "text/plain", "text/markdown", "text/csv", "text/tab-separated-values", "text/html",
              "application/json", "application/yaml",
              ".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log",
              ".yaml", ".yml", ".html", ".htm", ".png", ".jpg", ".jpeg", ".gif", ".webp",
            ],
          },
        ],
      },
    },
  };
}
