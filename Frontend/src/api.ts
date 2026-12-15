
// En développement (npm run dev) : Django tourne sur le port 8000 de la même machine.
// En ligne : /api est relayé vers Django par Vercel (voir Frontend/vercel.json).
export const API_URL = import.meta.env.DEV
  ? `http://${window.location.hostname}:8000/api`
  : "/api";

// Initialisation du cookie CSRF
export async function getCsrfToken(): Promise<string> {
  const response = await fetch(`${API_URL}/csrf/`, {
    method: "GET",
    credentials: "include",
  });

  if (!response.ok) {
    throw new Error("Impossible d'initialiser le cookie CSRF.");
  }

  const match = document.cookie.match(
    /(?:^|;\s*)csrftoken=([^;]+)/
  );

  if (!match) {
    throw new Error(
      "Cookie CSRF introuvable. Vérifiez la configuration Django."
    );
  }

  return decodeURIComponent(match[1]);
}

// Fonction générale de communication avec Django
export async function apiRequest<T = any>(
  endpoint: string,
  options: {
    method?: string;
    data?: unknown;
  } = {}
): Promise<T> {
  const method = options.method || "GET";

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  const unsafeMethod = !["GET", "HEAD", "OPTIONS", "TRACE"].includes(
    method.toUpperCase()
  );

  if (unsafeMethod) {
    headers["X-CSRFToken"] = await getCsrfToken();
  }

  const response = await fetch(
    `${API_URL}/${endpoint.replace(/^\/|\/$/g, "")}/`,
    {
      method,
      credentials: "include",
      headers,
      body: options.data !== undefined
        ? JSON.stringify(options.data)
        : undefined,
    }
  );

  const result = await response.json().catch(() => ({}));

  if (!response.ok) {
    const errorMessage =
      result.error ||
      result.detail ||
      result.message ||
      "Une erreur est survenue.";

    throw new Error(String(errorMessage));
  }

  return result as T;
}

export async function authPost(endpoint: string, data?: object) {
  return apiRequest(endpoint, {
    method: "POST",
    data: data || {},
  });
}
