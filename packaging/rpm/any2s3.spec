# RPM autonome de any2s3 pour RHEL 9 / Rocky / Alma.
# Construit par packaging/rpm/build-rpm.sh : toutes les dépendances Python (cp311,
# manylinux x86_64) sont embarquées dans /opt/any2s3/lib, l'installation est hors ligne.

%global debug_package %{nil}
%global _build_id_links none
%global __os_install_post %{nil}
%global __brp_mangle_shebangs %{nil}

Name:           any2s3
Version:        %{any2s3_version}
Release:        %{any2s3_release}%{?dist}
Summary:        Migration robuste de fichiers (NFS, SMB, local) vers S3, avec interface web
License:        MIT
URL:            https://github.com/Wajdiaoun/any2s3
Source0:        any2s3-%{version}-staging.tar.gz
BuildArch:      x86_64
AutoReqProv:    no

Requires:       python3.11
Requires:       util-linux
Requires(pre):  shadow-utils
# any2s3 s'appelait nfs2s3 jusqu'à la 0.6 : ce paquet le remplace (dnf install ./any2s3-*.rpm)
# en reprenant son utilisateur, ses réglages, ses profils, ses secrets et les copies en cours.
Provides:       nfs2s3 = %{version}-%{release}
Obsoletes:      nfs2s3 < 0.7.0
Requires(post): systemd
Requires(preun): systemd
Requires(postun): systemd

%description
any2s3 migre des données fichier vers un stockage S3 (Scality, MinIO, AWS...) :
reprise à la part près après un arrêt, vérification d'intégrité de bout en bout,
planification horaire du débit, proxy, profils exportables, interface web avec
comptes, secrets chiffrés et journal d'audit. Paquet autonome : aucun accès
internet n'est nécessaire à l'installation.

%prep
%setup -q -n staging

%build
# rien : tout est préparé par build-rpm.sh

%install
mkdir -p %{buildroot}/opt/any2s3 %{buildroot}%{_bindir} %{buildroot}%{_unitdir} \
         %{buildroot}%{_sysconfdir}/any2s3 %{buildroot}%{_sharedstatedir}/any2s3 \
         %{buildroot}%{_docdir}/any2s3
cp -a lib %{buildroot}/opt/any2s3/lib
install -m 0644 any2s3-main.py %{buildroot}/opt/any2s3/any2s3-main.py
install -m 0755 any2s3.sh %{buildroot}%{_bindir}/any2s3
ln -s any2s3 %{buildroot}%{_bindir}/nfs2s3
install -m 0644 any2s3.service %{buildroot}%{_unitdir}/any2s3.service
install -m 0640 server.yaml %{buildroot}%{_sysconfdir}/any2s3/server.yaml
install -m 0644 nginx-any2s3.conf profil-exemple.yaml README.fr.md README.md LICENSE %{buildroot}%{_docdir}/any2s3/

%pre
STATE=/var/lib/rpm-state/any2s3
# Reprise d'une installation nfs2s3 (0.6 et avant) : son service est arrêté proprement (les
# copies reprendront au démarrage d'any2s3), son utilisateur est renommé (même UID/GID : les
# droits déjà donnés sur les sources, groupes ou ACL, restent valables).
if getent passwd nfs2s3 >/dev/null && ! getent passwd any2s3 >/dev/null; then
    mkdir -p $STATE
    systemctl is-enabled nfs2s3.service >/dev/null 2>&1 && touch $STATE/was-enabled
    systemctl is-active nfs2s3.service >/dev/null 2>&1 && touch $STATE/was-active
    systemctl stop nfs2s3.service >/dev/null 2>&1 || :
    # une commande nfs2s3 lancée à la main sous cet utilisateur empêcherait le renommage
    for i in 1 2 3 4 5 6 7 8 9 10; do pgrep -u nfs2s3 >/dev/null 2>&1 || break; sleep 1; done
    if getent group nfs2s3 >/dev/null && ! getent group any2s3 >/dev/null; then
        groupmod -n any2s3 nfs2s3 || :
    fi
    if usermod -l any2s3 -d %{_sharedstatedir}/any2s3 -c "any2s3 - migration vers S3" nfs2s3; then
        touch $STATE/user-renamed
    else
        echo "any2s3 : l'utilisateur nfs2s3 n'a pas pu être renommé (processus en cours ?) ; un utilisateur any2s3 est créé : lui redonner les droits de lecture sur les sources." >&2
    fi
fi
getent group any2s3 >/dev/null || groupadd -r any2s3
getent passwd any2s3 >/dev/null || \
    useradd -r -g any2s3 -d %{_sharedstatedir}/any2s3 -s /sbin/nologin \
            -c "any2s3 - migration vers S3" any2s3
exit 0

%post
systemctl daemon-reload >/dev/null 2>&1 || :
# message d'accueil : première installation seulement (pas en reprise d'une installation nfs2s3)
if [ $1 -eq 1 ] && [ ! -d /var/lib/rpm-state/any2s3 ]; then
    cat <<'EOF'

any2s3 est installé. Pour démarrer :
  1. créer un administrateur :   any2s3 user add admin --role admin
  2. démarrer l'interface :      systemctl enable --now any2s3
  3. ouvrir http://127.0.0.1:8080 (HTTPS : voir /usr/share/doc/any2s3/nginx-any2s3.conf)
Réglages : /etc/any2s3/server.yaml   État et journaux : /var/lib/any2s3
L'utilisateur any2s3 doit pouvoir lire les répertoires sources (groupe ou ACL).

EOF
fi
exit 0

%preun
if [ $1 -eq 0 ]; then
    systemctl --no-reload disable --now any2s3.service >/dev/null 2>&1 || :
fi
exit 0

%postun
systemctl daemon-reload >/dev/null 2>&1 || :
if [ $1 -ge 1 ]; then
    systemctl try-restart any2s3.service >/dev/null 2>&1 || :
fi
exit 0

%posttrans
# Fin de la reprise d'une installation nfs2s3, une fois l'ancien paquet retiré.
STATE=/var/lib/rpm-state/any2s3
OLDV=%{_sharedstatedir}/nfs2s3
NEWV=%{_sharedstatedir}/any2s3
if [ -d $OLDV ] && [ ! -L $OLDV ]; then
    if [ -z "$(ls -A $NEWV 2>/dev/null)" ]; then
        # état, profils, secrets, journaux de copie : déplacés tels quels
        rmdir $NEWV 2>/dev/null || :
        mv $OLDV $NEWV
        chown any2s3:any2s3 $NEWV
        chmod 0750 $NEWV
        [ -e $STATE/user-renamed ] || chown -R any2s3:any2s3 $NEWV
        ln -s any2s3 $OLDV
        echo "any2s3 : données reprises de $OLDV (lien laissé à l'ancien emplacement)"
    else
        echo "any2s3 : $OLDV et $NEWV existent tous les deux ; $OLDV n'est pas touché" >&2
    fi
fi
OLDE=%{_sysconfdir}/nfs2s3
NEWE=%{_sysconfdir}/any2s3
if [ -d $OLDE ] && [ ! -L $OLDE ]; then
    # server.yaml modifié : rpm l'a gardé en .rpmsave en retirant nfs2s3
    if [ -f $OLDE/server.yaml.rpmsave ]; then
        cp -p $NEWE/server.yaml $NEWE/server.yaml.rpmnew
        cp -p $OLDE/server.yaml.rpmsave $NEWE/server.yaml
        rm -f $OLDE/server.yaml.rpmsave
    elif [ -f $OLDE/server.yaml ]; then
        cp -p $OLDE/server.yaml $NEWE/server.yaml
        rm -f $OLDE/server.yaml
    fi
    for f in $OLDE/* $OLDE/.[!.]*; do
        [ -e "$f" ] || continue
        [ -e "$NEWE/$(basename "$f")" ] || mv "$f" $NEWE/
    done
    chgrp -R any2s3 $NEWE 2>/dev/null || :
    if rmdir $OLDE 2>/dev/null; then
        ln -s any2s3 $OLDE
        echo "any2s3 : réglages repris de $OLDE (lien laissé à l'ancien emplacement)"
    fi
fi
command -v restorecon >/dev/null && restorecon -RF $NEWV $NEWE >/dev/null 2>&1 || :
systemctl daemon-reload >/dev/null 2>&1 || :
if [ -e $STATE/was-enabled ]; then
    systemctl enable any2s3.service >/dev/null 2>&1 || :
fi
if [ -e $STATE/was-active ]; then
    systemctl start any2s3.service >/dev/null 2>&1 || :
    echo "any2s3 : service redémarré sous son nouveau nom (systemctl status any2s3)"
fi
rm -rf $STATE
exit 0

%files
%license %{_docdir}/any2s3/LICENSE
%doc %{_docdir}/any2s3/README.fr.md
%doc %{_docdir}/any2s3/README.md
%doc %{_docdir}/any2s3/nginx-any2s3.conf
%doc %{_docdir}/any2s3/profil-exemple.yaml
/opt/any2s3
%{_bindir}/any2s3
%{_bindir}/nfs2s3
%{_unitdir}/any2s3.service
%dir %attr(0750, root, any2s3) %{_sysconfdir}/any2s3
%config(noreplace) %attr(0640, root, any2s3) %{_sysconfdir}/any2s3/server.yaml
%dir %attr(0750, any2s3, any2s3) %{_sharedstatedir}/any2s3

%changelog
* %{any2s3_date} Wajdi - %{version}-%{any2s3_release}
- Paquet autonome : moteur, CLI et interface web, dépendances Python embarquées
- 0.7.0 : nfs2s3 devient any2s3 ; remplace le paquet nfs2s3 et reprend ses données
