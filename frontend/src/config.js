const rawApiUrl = (process.env.REACT_APP_API_URL || "").trim().replace(/\/+$/, "");

export const API_BASE = rawApiUrl || `http://${window.location.hostname}:8000`;
export const WS_BASE = API_BASE.replace(/^http/, "ws");
