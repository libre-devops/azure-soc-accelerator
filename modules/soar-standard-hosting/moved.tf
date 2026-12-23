# The wait for the callback role is made only when calls between apps use a signed callback URL, so
# it is keyed by name and no longer a single resource.
moved {
  from = time_sleep.callback_role
  to   = time_sleep.callback_role["callback"]
}
