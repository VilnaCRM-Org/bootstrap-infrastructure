# The sealing key of a client cluster

Sealed Secrets encrypts each Secret with one key pair, so the encrypted form may lie in git. This is
for a cluster of a client (S23.5). Our own clusters follow the contract in `cluster-secrets.md`.

**Whoever has the private key can read every sealed Secret. Without it nobody can, and every Secret
must be made anew.** So make it once, store it offline and never let it renew by itself.
The component turns the renewal off and has no right to make a key.

**Not exercised yet** in a real client installation.

## Make the key

On a trusted computer, in a new folder on a disk that is not synchronised:

```bash
umask 077 && openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -subj /CN=sealed-secret -keyout sealing.key -out sealing.crt
```

`sealing.crt` is public: put it into your repository, people seal with it. `sealing.key` is secret:
never commit it, send it by mail or paste it into a chat.

## Store it offline

1. Encrypt it with a long password:

   ```bash
   openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -in sealing.key -out sealing.key.enc
   ```

2. Keep two copies on two offline media in two different places, and the password apart from both.
3. Write down where each copy is, the date, and the fingerprint:

   ```bash
   openssl x509 -in sealing.crt -noout -fingerprint -sha256
   ```

## Bring it into the cluster

Before the first installation of `sealed-secrets`:

```bash
kubectl -n kube-system create secret tls sealed-secrets-key --cert=sealing.crt --key=sealing.key
```

```bash
kubectl -n kube-system label secret sealed-secrets-key sealedsecrets.bitnami.com/sealed-secrets-key=active
```

The name must be exactly `sealed-secrets-key`: the controller may read no other Secret there.
Then delete the plain key:

```bash
shred -u sealing.key
```

## Seal a Secret

```bash
kubeseal --cert sealing.crt --format yaml < secret.yaml > sealed-secret.yaml
```

Delete `secret.yaml`, commit `sealed-secret.yaml`.

## Restore

Into a new cluster: decrypt the offline copy, run the two commands of "Bring it into the cluster",
and install `sealed-secrets`. The sealed Secrets in git work again.

```bash
umask 077 && openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in sealing.key.enc -out sealing.key
```

Do this once a year with a throwaway cluster, and write down the date.

## The key is lost or stolen

- **Lost**, the cluster still runs: read the Secret `sealed-secrets-key` from the cluster and store
  it as above.
- **Lost with the cluster:** make a new key and make every Secret anew.
- **Stolen:** a new key alone does not help, because old versions in git stay readable. Change every
  password and token that was ever sealed, then make a new key and seal the new values.
