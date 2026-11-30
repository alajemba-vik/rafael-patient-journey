import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "../../../api/core/session";
import { LoginPage } from "./LoginPage";

function renderLogin() {
  const router = createMemoryRouter(
    [
      { path: "/connexion", element: <LoginPage /> },
      { path: "/", element: <p>Accueil</p> },
    ],
    { initialEntries: ["/connexion"] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const QUICK_ACCOUNTS = "/api/v1/auth/quick-login/accounts";

/** Answer each API call by its address; quick login is off (no accounts) unless listed. */
function apiReplies(replies: Record<string, () => Response>) {
  vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const { pathname } = new URL((input as Request).url);
    return Promise.resolve((replies[pathname] ?? (() => Response.json([])))());
  });
}

async function submit(email: string, password: string) {
  await userEvent.type(screen.getByLabelText("Adresse e-mail"), email);
  await userEvent.type(screen.getByLabelText("Mot de passe"), password);
  await userEvent.click(screen.getByRole("button", { name: "Se connecter" }));
}

describe("LoginPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    session.end();
  });

  it("logs in and goes to the home page", async () => {
    apiReplies({ "/api/v1/auth/login": () => Response.json({ access_token: "tok", token_type: "bearer" }) });
    renderLogin();

    await submit("alex@example.com", "synthetic-password-1");

    expect(await screen.findByText("Accueil")).toBeInTheDocument();
    expect(session.getToken()).toBe("tok");
  });

  it("says so when the email or password is wrong", async () => {
    apiReplies({ "/api/v1/auth/login": () => Response.json({ detail: "Invalid" }, { status: 401 }) });
    renderLogin();

    await submit("alex@example.com", "wrong-password");

    expect(await screen.findByText("E-mail ou mot de passe incorrect.")).toBeInTheDocument();
    expect(session.getToken()).toBeNull();
  });

  it("offers no quick login when the API lists no accounts", async () => {
    apiReplies({});
    renderLogin();

    await screen.findByLabelText("Adresse e-mail");

    expect(screen.queryByLabelText("Connexion rapide (démo)")).not.toBeInTheDocument();
  });

  it("logs in as the profile chosen in the quick login list", async () => {
    apiReplies({
      [QUICK_ACCOUNTS]: () =>
        Response.json([{ id: "user-1", full_name: "Alex Synthetic", role: "secretary", discipline: null }]),
      "/api/v1/auth/quick-login": () => Response.json({ access_token: "quick-tok", token_type: "bearer" }),
    });
    renderLogin();

    await userEvent.selectOptions(
      await screen.findByLabelText("Connexion rapide (démo)"),
      "Chargé·e d’accueil · Alex Synthetic",
    );

    expect(await screen.findByText("Accueil")).toBeInTheDocument();
    expect(session.getToken()).toBe("quick-tok");
  });
});
