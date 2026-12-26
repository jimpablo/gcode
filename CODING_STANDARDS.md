# Coding standards

For code reviews: what `make check` cannot see.

- **Fix a problem where it starts.** Say in each finding where that is. Code that makes up for a weakness somewhere else is a finding of its own. For example, the Agent loop once had a `sleep` before every tool, because the file tools blocked gcode. The fix was to run the file tools in a thread.
- **Make a rare case impossible before you write code for it.** For example, the file tools refuse a named pipe, so gcode needs no alarm for getting stuck on one. When a rare case still needs code of its own, report it as a question to the owner: is this case worth the extra code?
