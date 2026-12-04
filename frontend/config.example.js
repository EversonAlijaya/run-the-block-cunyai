// Copy this file to config.js (same folder) and fill in your project's values.
// config.js is git-ignored, so it is never committed.
//
//   supabaseUrl:     the Project URL, e.g. https://abcdefghijklmnop.supabase.co
//                    (Supabase dashboard → the "Connect" button at the top of the project)
//   supabaseAnonKey: the publishable key (starts with sb_publishable_) from
//                    Settings → API Keys, or the legacy "anon" key (a long key starting with eyJ).
//
// Only ever use one of those public keys here: never the secret / service_role key,
// and never the database password.
//
//   planUrl:         optional. The route planner's /plan endpoint, e.g. http://localhost:8001/plan.
//                    Leave it empty to use the demo routes in fake_plans.js.
window.RTB_CONFIG = {
  supabaseUrl: "https://YOUR-PROJECT-REF.supabase.co",
  supabaseAnonKey: "YOUR-ANON-KEY",
  planUrl: "",
};
