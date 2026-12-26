// The Signs web app on Railway. See docs/Architecture.md, "Deployment".
// Preview with `railway config plan`; `railway config apply` makes it so.
import { bucket, defineRailway, github, postgres, preserve, project, ref, service } from "railway/iac";

// The museum is in Chicago. Railway's nearest region is Virginia, so everything
// lives there, together: the app reads the database and the bucket on every page.
const REGION = "us-east4-eqdc4a";
const BUCKET_REGION = "iad";

export default defineRailway(() => {
  const db = postgres("postgres", { region: REGION });
  // Uploaded files, such as templates and their images.
  const files = bucket("files", { region: BUCKET_REGION });

  const web = service("web", {
    source: github("The-Flip/signs", { branch: "main" }),
    build: { builder: "DOCKERFILE", dockerfilePath: "Dockerfile" },
    preDeploy: "python manage.py migrate --noinput",
    healthcheck: "/healthz",
    deploy: { restartPolicyType: "ON_FAILURE" },
    // One instance, in REGION. IaC places a service by its replicas; deploy.region
    // reads back as unset, so it showed as a change on every plan.
    replicas: { [REGION]: 1 },
    domains: ["signs.theflip.museum"],
    env: {
      DATABASE_URL: db.env.DATABASE_URL,
      // Railway generated these once, from `${{secret(64)}}`, and preserve() keeps the
      // values and DJANGO_SECRET_KEY's seal: a new value would sign everyone out and
      // break the CLI's token. A new environment needs them set by hand. The CLI reads
      // SIGNS_API_TOKEN, so it was never sealed.
      DJANGO_SECRET_KEY: preserve(),
      SIGNS_API_TOKEN: preserve(),
      BUCKET: ref(files, "BUCKET"),
      BUCKET_ENDPOINT: ref(files, "ENDPOINT"),
      BUCKET_REGION: ref(files, "REGION"),
      BUCKET_ACCESS_KEY_ID: ref(files, "ACCESS_KEY_ID"),
      BUCKET_SECRET_ACCESS_KEY: ref(files, "SECRET_ACCESS_KEY"),
    },
  });

  return project("signs", {
    resources: [db, files, web],
    // Set on Railway, never here, whether or not they're set yet: the domain, what
    // FlipFix issues for Signs, and which uploaded template machine signs use.
    variables: {
      ignore: ["web/ALLOWED_HOSTS", "web/FLIPFIX_*", "web/SIGNS_MACHINE_TEMPLATE_ASSET"],
    },
  });
});
