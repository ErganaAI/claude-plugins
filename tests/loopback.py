"""The HTTP server of every test that needs one, on this machine alone:

    httpd = loopback.Server(("127.0.0.1", 0), Handler)
    loopback.serve(Handler, port_file)     a shell suite's: tests/loopback.sh waits for the file

http.server's own server_bind asks for the name of 127.0.0.1 (socket.getfqdn), a reverse DNS lookup that takes about
35 s on GitHub's macOS machines (#300). No test reads that name: this one keeps the address.
"""
import os
import socketserver
from http.server import ThreadingHTTPServer


class Server(ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve(handler, port_file):
    """Writes the port, whole, once it listens; then serves until the process is stopped."""
    httpd = Server(("127.0.0.1", 0), handler)
    with open(port_file + ".tmp", "w") as f:
        f.write(str(httpd.server_address[1]))
    os.replace(port_file + ".tmp", port_file)
    httpd.serve_forever()
