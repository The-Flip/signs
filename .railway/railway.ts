// The Signs web app on Railway. See docs/Architecture.md, "Deployment".
// Preview with `railway config plan`; `railway config apply` makes it so.
import { defineRailway, github, postgres, preserve, project, service } from "railway/iac";

export default defineRailway(() => {
  const db = postgres("postgres");

  const web = service("web", {
    source: github("The-Flip/signs", { branch: "main" }),
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    preDeploy: "python manage.py migrate --noinput",
    healthcheck: "/healthz",
    deploy: { restartPolicyType: "ON_FAILURE" },
    env: {
      DATABASE_URL: db.env.DATABASE_URL,
      // Railway makes these once. The CLI needs to read SIGNS_API_TOKEN, so it isn't sealed.
      DJANGO_SECRET_KEY: { generator: "${{secret(64)}}", isSealed: true },
      SIGNS_API_TOKEN: { generator: "${{secret(64)}}" },
      // Set on Railway, never here: the domain, and what FlipFix issues for Signs.
      ALLOWED_HOSTS: preserve(),
      FLIPFIX_API_KEY: preserve(),
      FLIPFIX_OAUTH_CLIENT_ID: preserve(),
      FLIPFIX_OAUTH_CLIENT_SECRET: preserve(),
    },
  });

  return project("signs", { resources: [db, web] });
});
