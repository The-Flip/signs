// The Signs web app on Railway. See docs/Architecture.md, "Deployment".
// Preview with `railway config plan`; `railway config apply` makes it so.
import { bucket, defineRailway, github, postgres, project, ref, service } from "railway/iac";

export default defineRailway(() => {
  const db = postgres("postgres");
  // Uploaded files, such as templates and their images. Near the web service, which
  // reads a template's folder for every PDF preview.
  const files = bucket("files", { region: "sjc" });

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
      BUCKET: ref(files, "BUCKET"),
      BUCKET_ENDPOINT: ref(files, "ENDPOINT"),
      BUCKET_REGION: ref(files, "REGION"),
      BUCKET_ACCESS_KEY_ID: ref(files, "ACCESS_KEY_ID"),
      BUCKET_SECRET_ACCESS_KEY: ref(files, "SECRET_ACCESS_KEY"),
    },
  });

  return project("signs", {
    resources: [db, files, web],
    // Set on Railway, never here, whether or not they're set yet: the domain, and
    // FlipFix's address and what it issues for Signs.
    variables: { ignore: ["web/ALLOWED_HOSTS", "web/FLIPFIX_*"] },
  });
});
