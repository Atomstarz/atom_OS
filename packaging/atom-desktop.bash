# Loaded on first completion by bash-completion. Never run a desktop command.
_atom_desktop() {
    local words
    COMPREPLY=()
    case "$COMP_CWORD" in
        1) words='start update safe session settings setup terminal live files launcher windows controls apps profiles monitor doctor bench disk restore' ;;
        2) case "${COMP_WORDS[1]}" in
               terminal) words='--info --help' ;;
               live) words="--check --ventoy --directory --help" ;;
               profiles) words='list show save apply export --help' ;;
               bench) words='--json' ;;
               disk) words='--details --help' ;;
               *) return 0 ;;
           esac ;;
        4) [[ ${COMP_WORDS[1]} == profiles && ${COMP_WORDS[2]} == apply ]] || return 0
           words='--open' ;;
        *) return 0 ;;
    esac
    mapfile -t COMPREPLY < <(compgen -W "$words" -- "${COMP_WORDS[COMP_CWORD]}")
}
complete -F _atom_desktop atom-desktop
