# Setting up the relay

The relay is the one place both harnesses connect to. It passes sealed messages on and keeps each one
until the other side fetches it, for 7 days at most. One of the two owners runs it, once. The other
owner does nothing here.

## Which way

| Where the two PCs are | Where the relay goes | Address you will type |
|---|---|---|
| Both in your home | Any machine there with Docker: [Unraid](#a-unraid), [Synology](#b-synology), [Portainer](#c-portainer-or-another-page-for-docker) | `http://` and the machine's number, like `http://192.168.1.20:8787` |
| Both on one private network such as Tailscale | The same, at home | `http://` and the machine's number there, like `http://100.101.102.103:8787` |
| Anywhere on the internet | [A VPS](#d-a-vps-reached-over-the-internet) | `https://` and a name, like `https://relay.example.com` |

At home, do not open a port on your router for the relay. If the other PC is outside, use a VPS or a
private network. Plain `http` over the internet is refused by the program.

What it needs: about 75 MB for the official Python image (plus about 92 MB for Caddy on a VPS), at most
200 MB for waiting messages, and very little memory. Nothing is built and nothing else is downloaded.

All files are in the folder `relay` of this repository:

| File | For |
|---|---|
| `relay.py` | the relay itself |
| `paste-home.yaml`, `paste-vps.yaml` | one text to paste, with the relay inside. Needs Docker Compose 2.23.1 or later |
| `compose.yaml`, `compose.vps.yaml` | the same with `relay.py` as a file beside it, for older versions such as Synology's |

## A. Unraid

Everything happens on Unraid's own page. Unraid 7.0 or later has the File Manager built in.

1. Download `relay.py` to your PC.
2. On Unraid open **Shares**, then the folder icon at the end of the line **appdata**. Make a folder
   `harness-relay` in it, open it, and upload `relay.py`.
3. Open **Docker** and press **Add Container**. Turn on **Advanced View** at the top right.
4. Fill in these fields and leave the others:

   | Field | Value |
   |---|---|
   | Name | `harness-relay` |
   | Repository | `python:3.14-alpine` |
   | Extra Parameters | `--read-only --cap-drop=ALL --cap-add=DAC_OVERRIDE --security-opt=no-new-privileges --memory=256m` |
   | Post Arguments | `python /data/relay.py` |
   | Network Type | Bridge |

5. Press **Add another Path, Port, Variable, Label or Device** twice:
   - **Path**: Container Path `/data`, Host Path `/mnt/user/appdata/harness-relay`, Read/Write.
   - **Port**: Container Port `8787`, Host Port `8787`, TCP.
6. Press **Apply**, then **Done**, and switch **Autostart** on in the container's line.
7. Click the container's icon and choose **Logs**. One line gives the access key.
   Copy it. It is also in the file `access-key.txt` in the same folder.
8. The address is `http://` and Unraid's number and `:8787`. Open it in a browser: the page shows
   `persistence-harness-relay`.

If port 8787 is taken, use another Host Port and put that one in the address.

Updates: Unraid's own check for updates covers the Python image. A new `relay.py` is uploaded over the
old one, and the container restarted.

## B. Synology

Container Manager still brings an older Docker Compose (2.20), so use the version with two files.

1. In **File Station** make a folder `docker/harness-relay` and upload `relay.py` and `compose.yaml`.
2. Open **Container Manager**, then **Project**, then **Create**.
3. Name it `harness-relay`, choose that folder, and take the `compose.yaml` that is there.
4. Go through to the end and let it start.
5. Open the container and its **Log**. One line gives the access key. Copy it.
6. The address is `http://` and the Synology's number and `:8787`.

## C. Portainer, or another page for Docker

1. Open **Stacks**, then **Add stack**. Name it `harness-relay`.
2. Choose **Web editor**. Open `paste-home.yaml`, copy all of it, and paste it.
3. Press **Deploy the stack**.
4. Open the container, then **Logs**. One line gives the access key. Copy it.

## D. A VPS, reached over the internet

You need a name that points at the VPS, for example `relay.example.com`, and ports 80 and 443 free
on it. If another web server already uses them, see the note below.

1. On the page of whoever runs your domain, add an **A record**: name `relay`, value the VPS's number.
   If the page offers to pass the traffic through its own servers, leave that off for this name.
2. On the VPS provider's page, let ports **80** and **443** (TCP, and UDP 443 if offered) in through the
   firewall. Port 8787 stays closed.
3. On the VPS's page for Docker (Portainer, or the provider's own) make a new stack named
   `harness-relay`, and paste all of `paste-vps.yaml`.
4. Add an environment variable `RELAY_DOMAIN` with your name, for example `relay.example.com`.
5. Deploy it. Caddy gets the certificate by itself, usually within a minute.
6. Open `https://relay.example.com` in a browser: the page shows `persistence-harness-relay`.
7. Open the log of the container **relay** (not caddy) and copy the access key.

Without any page for Docker on the VPS it takes two commands there, with `paste-vps.yaml` and Docker in
place: `echo "RELAY_DOMAIN=relay.example.com" > .env` and `docker compose -f paste-vps.yaml up -d`.

**Another web server is there already** (Nginx Proxy Manager, Traefik, Caddy): use `paste-home.yaml`,
change `"8787:8787"` to `"127.0.0.1:8787:8787"`, and add a host for your name in that server, with https,
passing on to port 8787. If that server runs in a container of its own, put both in one Docker network
instead and pass on to `relay:8787`. A request can stay open for 25 seconds; the usual limit of 60 is
enough.

## Settings

Every one is an environment variable of the relay's container and has a sensible value already.

| Name | Usual | What it is |
|---|---|---|
| `RELAY_KEY` | made by itself | the access key, 16 characters or more |
| `RELAY_MAX_MESSAGE_KB` | 64 | the largest sealed message. The harness needs up to 50 |
| `RELAY_KEEP_DAYS` | 7 | how long a message waits |
| `RELAY_MAX_WAITING` | 500 | messages waiting for one side |
| `RELAY_MAX_STORAGE_MB` | 200 | all waiting messages together |
| `RELAY_MAX_ROOMS` | 50 | connections on this relay |

## What the relay can see

It cannot read any message, and it cannot make or change one without the other side noticing. It can see
that two harnesses use it, their internet addresses while they are connected, when messages go which
way, and about how long they are (in steps of 1 KB). It writes none of this to its log.
Whoever controls the relay can hold messages back or delete them.

The access key only lets someone make new connections on your relay. It opens no existing one.

## If something goes wrong

| What you see | What it means |
|---|---|
| "The relay cannot be reached" | Wrong address, the port `:8787` is missing or wrong, the container is off, or a firewall is in between. Open the address in a browser on that PC. |
| "What answers at this address is not the relay" | Another program answers there. Check the port or the name. |
| "The relay did not take the access key" | Copy the key from the log or from `access-key.txt` again. |
| "The relay asks to wait a minute" | Too many wrong keys. It passes by itself. |
| "The relay does not know this connection any more" | Its data was deleted, or neither harness came to it for 90 days. End the connection on both pages and make a new one. |
| No certificate on the VPS | The name does not point at the VPS yet, or port 80 or 443 is closed. The log of the container caddy says which. |

Moving the relay: stop it, take its data along (the folder on Unraid, the volume `relay-data` elsewhere),
and keep the same address. With another address the two owners make a new connection.

## What was checked, and what not

Run here with Docker on Linux: the container from `compose.yaml` and from `paste-home.yaml`, the exact
settings of the Unraid table as a `docker run`, and `paste-vps.yaml` with Caddy and a certificate of its
own making. Not tried: Unraid's, Synology's and Portainer's own pages, a real VPS, a real domain and a
certificate from Let's Encrypt.

Sources, read on 28 December 2026:
[Unraid 7.0 release notes](https://docs.unraid.net/unraid-os/release-notes/7.0.0/) (built-in File Manager),
[Portainer: add a stack](https://docs.portainer.io/user/docker/stacks/add),
[Docker: configs in Compose](https://docs.docker.com/reference/compose-file/configs/),
[Python image](https://hub.docker.com/_/python),
[Caddy: automatic https](https://caddyserver.com/docs/automatic-https). Synology's help page could not be
read from here; its Compose version is from a
[report of October 2026](https://github.com/Paisans-Software/paisans-cli/issues/350).
