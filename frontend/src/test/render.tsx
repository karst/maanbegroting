import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { Providers } from "../components/Providers";
import i18n from "../lib/i18n";

export function renderWithApp(children: ReactNode) {
  void i18n.changeLanguage("en");
  return render(
    <Providers>
      <MemoryRouter>{children}</MemoryRouter>
    </Providers>,
  );
}
