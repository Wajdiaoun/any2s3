# RPM autonome de nfs2s3 pour RHEL 9 / Rocky / Alma.
# Construit par packaging/rpm/build-rpm.sh : toutes les dépendances Python (cp311,
# manylinux x86_64) sont embarquées dans /opt/nfs2s3/lib, l'installation est hors ligne.

%global debug_package %{nil}
%global _build_id_links none
%global __os_install_post %{nil}
%global __brp_mangle_shebangs %{nil}

Name:           nfs2s3
Version:        %{nfs2s3_version}
Release:        %{nfs2s3_release}%{?dist}
Summary:        Migration robuste de fichiers (NFS, SMB, local) vers S3, avec interface web
License:        MIT
URL:            https://github.com/Wajdiaoun/nfs2s3
Source0:        nfs2s3-%{version}-staging.tar.gz
BuildArch:      x86_64
AutoReqProv:    no

Requires:       python3.11
Requires:       util-linux
Requires(pre):  shadow-utils
Requires(post): systemd
Requires(preun): systemd
Requires(postun): systemd

%description
nfs2s3 migre des données fichier vers un stockage S3 (Scality, MinIO, AWS...) :
reprise à la part près après un arrêt, vérification d'intégrité de bout en bout,
planification horaire du débit, proxy, profils exportables, interface web avec
comptes, secrets chiffrés et journal d'audit. Paquet autonome : aucun accès
internet n'est nécessaire à l'installation.

%prep
%setup -q -n staging

%build
# rien : tout est préparé par build-rpm.sh

%install
mkdir -p %{buildroot}/opt/nfs2s3 %{buildroot}%{_bindir} %{buildroot}%{_unitdir} \
         %{buildroot}%{_sysconfdir}/nfs2s3 %{buildroot}%{_sharedstatedir}/nfs2s3 \
         %{buildroot}%{_docdir}/nfs2s3
cp -a lib %{buildroot}/opt/nfs2s3/lib
install -m 0644 nfs2s3-main.py %{buildroot}/opt/nfs2s3/nfs2s3-main.py
install -m 0755 nfs2s3.sh %{buildroot}%{_bindir}/nfs2s3
install -m 0644 nfs2s3.service %{buildroot}%{_unitdir}/nfs2s3.service
install -m 0640 server.yaml %{buildroot}%{_sysconfdir}/nfs2s3/server.yaml
install -m 0644 nginx-nfs2s3.conf profil-exemple.yaml README.fr.md README.md LICENSE %{buildroot}%{_docdir}/nfs2s3/

%pre
getent group nfs2s3 >/dev/null || groupadd -r nfs2s3
getent passwd nfs2s3 >/dev/null || \
    useradd -r -g nfs2s3 -d %{_sharedstatedir}/nfs2s3 -s /sbin/nologin \
            -c "nfs2s3 - migration vers S3" nfs2s3
exit 0

%post
systemctl daemon-reload >/dev/null 2>&1 || :
if [ $1 -eq 1 ]; then
    cat <<'EOF'

nfs2s3 est installé. Pour démarrer :
  1. créer un administrateur :   nfs2s3 user add admin --role admin
  2. démarrer l'interface :      systemctl enable --now nfs2s3
  3. ouvrir http://127.0.0.1:8080 (HTTPS : voir /usr/share/doc/nfs2s3/nginx-nfs2s3.conf)
Réglages : /etc/nfs2s3/server.yaml   État et journaux : /var/lib/nfs2s3
L'utilisateur nfs2s3 doit pouvoir lire les répertoires sources (groupe ou ACL).

EOF
fi
exit 0

%preun
if [ $1 -eq 0 ]; then
    systemctl --no-reload disable --now nfs2s3.service >/dev/null 2>&1 || :
fi
exit 0

%postun
systemctl daemon-reload >/dev/null 2>&1 || :
if [ $1 -ge 1 ]; then
    systemctl try-restart nfs2s3.service >/dev/null 2>&1 || :
fi
exit 0

%files
%license %{_docdir}/nfs2s3/LICENSE
%doc %{_docdir}/nfs2s3/README.fr.md
%doc %{_docdir}/nfs2s3/README.md
%doc %{_docdir}/nfs2s3/nginx-nfs2s3.conf
%doc %{_docdir}/nfs2s3/profil-exemple.yaml
/opt/nfs2s3
%{_bindir}/nfs2s3
%{_unitdir}/nfs2s3.service
%dir %attr(0750, root, nfs2s3) %{_sysconfdir}/nfs2s3
%config(noreplace) %attr(0640, root, nfs2s3) %{_sysconfdir}/nfs2s3/server.yaml
%dir %attr(0750, nfs2s3, nfs2s3) %{_sharedstatedir}/nfs2s3

%changelog
* %{nfs2s3_date} Wajdi - %{version}-%{nfs2s3_release}
- Paquet autonome : moteur, CLI et interface web, dépendances Python embarquées
