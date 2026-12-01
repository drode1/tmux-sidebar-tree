#!/bin/sh
# tmux 3.8 использует JSON для layout v2. JSON::PP входит в системный Perl.
exec /usr/bin/perl - "$@" <<'PERL'
use strict;
use warnings;
use JSON::PP ();
use List::Util qw(min max);

my ($action, $socket, $win, $pick, $session, $client) = @ARGV;
my $switch = $action eq 'pick';
my $show = $switch || $action eq 'show';
die "sidebar: invalid layout target or action\n"
    unless defined($win) && $win =~ /^\@\d+$/ &&
        ($show ? @ARGV == ($switch ? 6 : 4) && $pick =~ /^%\d+$/ &&
            (!$switch || ($session =~ /^\$\d+$/ && length $client))
        : @ARGV == 3 && $action =~ /^(?:width|fit|restore)$/);
my @tmux = ('tmux', '-S', $socket);
my $target = $switch ? "$session:$win" : $win;

sub tmux_lines {
    open my $in, '-|', @tmux, @_ or die $!;
    my @lines = <$in>;
    close $in or exit 1;
    chomp @lines;
    return @lines;
}

# Один снимок, включая индексы и ID. При применении tmux игнорирует поле I:
# сортирует листья по i и раздаёт их панелям в порядке индексов.
my $identity = '#{P:#{pane_index}:#{pane_id}|}';
my @size_fields = ('#{window_width}', '#{window_height}', '#{@sidebar-width-px}',
    '#{window_cell_width}', '#{?#{==:#{client_name},#{window_active_clients_list}},#{client_cell_width},}');
my @layout_fields = ($identity, '#{P:#{?@sidebar-tree,#{pane_id},}}',
    '#{pane_id}', '#{window_layout}', '#{@sidebar-view-layout}', '#{@sidebar-view-pane}',
    '#{window_zoomed_flag}', '#{window_modal_pane}', '#{P:#{?#{==:#{pane-border-lines},none},#{pane_id}|,}}');
my @pick_fields = ('#{window-size}', '#{status}', '#{window_active_clients}',
    '#{P:#{?#{&&:#{@sidebar-ready},#{==:#{pane_current_command},sidebar-tree}},#{pane_pid},}}');
my @args = ('display-message', '-p', '-t', $target, join "\t", @size_fields,
    ($action eq 'width' ? () : @layout_fields), ($switch ? @pick_fields : ()));
push @args, ';', 'list-clients', '-F',
    "#{client_name}\t#{client_width}\t#{client_height}\t#{client_cell_width}\t#{client_flags}" if $switch;
my ($line, @clients) = tmux_lines(@args);
exit 1 unless defined $line;
my ($w, $h, $px, $window_cell, $active_cell, $signature, $tree, $focus, $live, $saved,
    $shown, $zoom, $modal, $borderless, $size_policy, $status, $visible, $preview_pid) = split /\t/, $line, -1;
my $cell_width = $active_cell || $window_cell || 8;

sub requested_width {
    my ($cols) = @_;
    die "Sidebar: \@sidebar-width-px must be a positive integer\n" unless $px =~ /^\d+$/ && $px > 0;
    return max(0, min($cols-2, max(1, int(($px + int($cell_width/2))/$cell_width))));
}
if ($action eq 'width') {
    print requested_width($w), "\n";
    exit 0;
}
exit 0 if $action eq 'restore' && !$shown;
exit 0 if $action eq 'fit' && ($zoom || $modal || (!$shown && !$tree));
die "sidebar: window has a modal pane\n" if $modal && $show;

my ($next_w, $next_h) = ($w, $h);
if ($switch && @clients == 1) {
    my ($name, $cw, $ch, $ccell, $flags) = split /\t/, $clients[0], -1;
    if ($name eq $client && $cw && $ch && $flags !~ /(?:^|,)(?:control-mode|suspended)(?:,|$)/) {
        $cell_width = $ccell || $cell_width;
        # With one sizing client, prepare the destination at the size it
        # will have on entry. Leave the size policy to tmux with other clients.
        if ($size_policy ne 'manual') {
            my $rows = $status eq 'off' ? 0 : $status eq 'on' ? 1 : $status;
            ($next_w, $next_h) = ($cw, $ch > $rows ? $ch-$rows : $ch);
        }
    }
}
my %index = reverse ($signature =~ /(\d+):(%\d+)\|/g);
my @ids = sort { $index{$a} <=> $index{$b} } keys %index;
my @work = grep { $_ ne $tree } @ids;
if ($show) {
    die "sidebar: pane or sidebar no longer in $win\n" unless $tree && exists $index{$pick} && $pick ne $tree;
    die "sidebar: window is too narrow\n" unless $next_w >= 3;
}
my $json = JSON::PP->new->canonical;
my $current = $json->decode($live);
my $original = $saved ? $json->decode($saved) : $current;

sub leaves {
    my ($c) = @_;
    return ($c) if $c->{t} eq 'p';
    return map { leaves($_) } @{$c->{c}};
}
my @old = sort { $a->{i} <=> $b->{i} } leaves($original->{L});
my $same = join(',', @ids) eq join(',', map { $_->{I} } @old);
my %cells = map { $_->{I} => $_ } leaves($current->{L});
my $left = $tree && $cells{$tree} ? min(max(1, $cells{$tree}{w}), max(1, $w-2)) : 0;

sub cell {
    my ($id, $w, $h, $x, $y) = @_;
    return { t=>'p', I=>$id, i=>0+$index{$id}, w=>0+$w, h=>0+$h, x=>0+$x, y=>0+$y };
}
sub row {
    my ($w, $h, $x, $y, $dir, @children) = @_;
    return { t=>$dir, w=>0+$w, h=>0+$h, x=>0+$x, y=>0+$y, c=>\@children };
}

# При изменении состава окна создаём обычную плитку именно для живых ID.
# Не поручаем tmux обрезать старый layout: это может подменить панели местами.
sub grid {
    my ($ids, $w, $h, $x, $y) = @_;
    my $n = @$ids;
    return cell($ids->[0], $w, $h, $x, $y) if $n == 1;
    my ($across, $cap, $other) = $w >= $h ? (1,$w,$h) : (0,$h,$w);
    my $cross = int(($other+1)/2);
    my $n1 = int($n/2);
    # Делим по целому числу мест под панели, оставляя место для разделителя.
    my $slots = int(($cap+1)/2);
    my $lanes = min($slots-1, max(1, int($slots/2)));
    $n1 = min($lanes*$cross, max($n-($slots-$lanes)*$cross, $n1));
    my $size = 2*$lanes-1;
    my $rest = $cap-1-$size;
    my ($a, $b) = ([@$ids[0..$n1-1]], [@$ids[$n1..$n-1]]);
    return $across ? row($w,$h,$x,$y,'h',grid($a,$size,$h,$x,$y),grid($b,$rest,$h,$x+$size+1,$y))
                   : row($w,$h,$x,$y,'v',grid($a,$w,$size,$x,$y),grid($b,$w,$rest,$x,$y+$size+1));
}
sub normal_layout {
    my $offset = $left && @work ? $left+1 : 0;
    my @panes = $offset ? @work : @ids;
    my $width = max(1,$w-$offset);
    # У окна может быть больше панелей, чем помещается в текущем терминале.
    my $height = max($h, 2*int((@panes+int(($width+1)/2)-1)/int(($width+1)/2))-1);
    my $root = grid(\@panes,$width,$height,$offset,0);
    $root = row($offset+$width,$height,0,0,'h',cell($tree,$left,$height,0,0),$root) if $offset;
    return { V=>2, L=>$root };
}

# The base work pane and its overlays occupy the same rectangle. Float
# borders count towards coverage and must fit without tmux clamping them.
my %no_border = map { $_ => 1 } ($borderless =~ /(%\d+)\|/g);
sub view_layout {
    my ($sel) = @_;
    my $x = $left+1;
    my $width = $w-$x;
    my ($under) = grep { $_ ne $sel } @work;
    my @c = (cell($tree,$left,$h,0,0), cell($under,$width,$h,$x,0));
    my $z = 1;
    for my $id (grep { $_ ne $under } @work) {
        my $inset = !$no_border{$id} && $h > 2 ? 1 : 0;
        my $right_border = !$no_border{$id} && $width > 1 ? 1 : 0;
        my $c = cell($id,$width-$right_border,$h-2*$inset,$x,$inset);
        $c->{z} = $id eq $sel ? 0 : $z++;
        push @c, $c;
    }
    return { V=>2, L=>row($w,$h,0,0,'h',@c) };
}

# Аргументы списка команд if-shell проходят ещё один разбор самим tmux.
sub quote_arg {
    my ($arg) = @_;
    $arg =~ s/'/'\\''/g;
    return "'$arg'";
}
my @cmd;
sub option {
    my ($name,$value) = @_;
    push @cmd, defined $value ? "set-option -w -t $win $name ".quote_arg($value) : "set-option -wu -t $win $name";
}
sub layout {
    my ($l) = @_;
    push @cmd, "select-layout -t $win ".quote_arg($json->encode($l));
}
sub view {
    my ($sel, $active) = @_;
    my $wanted = view_layout($sel);
    # Focus/history changes do not invalidate geometry or require a redraw.
    delete @{$_}{qw(a l)} for leaves($current->{L});
    return if !$zoom && $json->encode($current) eq $json->encode($wanted);
    for my $c (leaves($wanted->{L})) {
        $c->{a} = JSON::PP::true if $show && $c->{I} eq $active;
        $c->{l} = 0 if $c->{I} eq ($active eq $tree ? $sel : $tree);
    }
    layout($wanted);
}

my $size = '#{window_width}x#{window_height}:#{window_zoomed_flag}';
my $guard = "#{&&:#{==:$identity,$signature},#{==:$size,${w}x$h:$zoom}}";
if ($action eq 'restore' || ($action eq 'fit' && $shown && (!$same || !$left || !exists $index{$shown}))) {
    layout($same ? $original : normal_layout());
    option('@sidebar-view-layout',undef);
    option('@sidebar-view-pane',undef);
} elsif ($show && @work == 1) {
    # A singleton needs no overlay. Prepare the two tiles only when needed.
    my $width = requested_width($next_w);
    if ($shown || $width != $left || $next_w != $w || $next_h != $h) {
        ($w, $h, $left) = ($next_w, $next_h, $width);
        layout(normal_layout());
    } elsif ($zoom) {
        push @cmd, "resize-pane -Z -t $pick";
    }
    if ($shown) {
        option('@sidebar-view-layout',undef);
        option('@sidebar-view-pane',undef);
    }
} elsif ($show || $shown) {
    if ($show && (!$shown || !$same)) {
        option('@sidebar-view-layout', $json->encode($same ? $original : normal_layout()));
    }
    my $sel = $show ? $pick : $focus eq $tree ? $shown : $focus;
    ($w, $h, $left) = ($next_w, $next_h, requested_width($next_w));
    exit 0 unless $left;
    view($sel, $show ? $sel : $focus);
    option('@sidebar-view-pane',$sel) if $sel ne $shown;
} elsif ($left && @work) {
    my $width = requested_width($w);
    push @cmd, "resize-pane -t $tree -x $width" if $width && $left != $width;
}
my $paint_event;
if ($switch && !$visible && $preview_pid) {
    # Prepare only an unseen tree. A visible tree may be handling a pick
    # itself, and its cursor belongs to the client already using it.
    $paint_event = "\@sidebar-painted-$$";
    push @cmd, "set-option -p -t $tree \@sidebar-preview ".quote_arg("$session:$$"),
        "run-shell -b ".quote_arg("kill -USR1 $preview_pid 2>/dev/null || :"),
        'display-message -p waiting', "wait-for -E $paint_event",
        "set-option -pqu -t $tree \@sidebar-preview";
}
push @cmd, 'switch-client -c '.quote_arg($client)." -t $target.$pick" if $switch;
exit 0 unless @cmd;

# Check pane IDs and the size used by the snapshot before applying a layout.
push @cmd, 'display-message -p applied';
open my $out, '-|', @tmux, 'if-shell', '-F', '-t', $target, $guard, join(' ; ', @cmd) or die $!;
my $applied = <$out>;
if (defined($applied) && $applied eq "waiting\n") {
    # A stopped or outdated renderer must not prevent the client switching.
    require IO::Select;
    tmux_lines('set-hook', '-E', $paint_event) unless IO::Select->new($out)->can_read(0.25);
    $applied = <$out>;
}
close $out or exit 1;
exit 0 if $action eq 'fit' && !defined $applied;
die "sidebar: window changed\n" unless defined $applied && $applied eq "applied\n";
PERL
