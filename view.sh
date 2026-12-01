#!/bin/sh
# tmux 3.8 использует JSON для layout v2. JSON::PP входит в системный Perl.
exec /usr/bin/perl - "$@" <<'PERL'
use strict;
use warnings;
use JSON::PP ();
use List::Util qw(min max);

my ($action, $socket, $win, $pick) = @ARGV;
die "usage: view.sh show SOCKET \@WINDOW %PANE | restore|resize SOCKET \@WINDOW\n"
    unless defined($win) && $win =~ /^\@\d+$/ &&
        (($action eq 'show' && @ARGV == 4 && $pick =~ /^%\d+$/) ||
         ($action =~ /^(?:restore|resize)$/ && @ARGV == 3));
my @tmux = ('tmux', '-S', $socket);
my $json = JSON::PP->new->canonical;

# Один снимок, включая индексы и ID. При применении tmux игнорирует поле I:
# сортирует листья по i и раздаёт их панелям в порядке индексов.
my $identity = '#{P:#{pane_index}:#{pane_id}|}';
my $fmt = join "\t", $identity, '#{P:#{?@sidebar-tree,#{pane_id},}}',
    '#{window_width}', '#{window_height}', '#{pane_id}', '#{window_layout}',
    '#{@sidebar-view-layout}', '#{@sidebar-view-pane}', '#{window_zoomed_flag}',
    '#{window_modal_pane}';
open my $in, '-|', @tmux, 'display-message', '-p', '-t', $win, $fmt or die $!;
my $line = <$in>;
close $in or exit 1;
exit 1 unless defined $line;
chomp $line;
my ($signature, $tree, $w, $h, $focus, $live, $saved, $shown, $zoom, $modal) = split /\t/, $line, -1;
exit 0 if $action ne 'show' && !$shown;
die "sidebar: window has a modal pane\n" if $modal && $action eq 'show';
my %index = reverse ($signature =~ /(\d+):(%\d+)\|/g);
my @ids = sort { $index{$a} <=> $index{$b} } keys %index;
my @work = grep { $_ ne $tree } @ids;
if ($action eq 'show') {
    die "sidebar: pane or sidebar no longer in $win\n" unless $tree && exists $index{$pick} && $pick ne $tree;
    die "sidebar: window is too narrow\n" unless $w >= 3;
    # A single work pane already fills the work area. Saving a view here
    # would make the layout hook rearrange the user's next split.
    exit 0 if @work == 1 && !$shown && !$zoom;
}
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

# Только рабочие панели перекрывают друг друга. В основании две реальные
# плитки, поэтому ширина PTY дерева всегда равна ширине левой колонки.
sub view_layout {
    my ($sel, $active) = @_;
    my $x = $left+1;
    my $width = $w-$x;
    my ($under) = grep { $_ ne $sel } @work;
    $under //= $sel;
    my @c = (cell($tree,$left,$h,0,0), cell($under,$width,$h,$x,0));
    my $z = 1;
    for my $id (grep { $_ ne $under } @work) {
        my $c = cell($id,$width,$h,$x,0);
        $c->{z} = $id eq $sel ? 0 : $z++;
        push @c, $c;
    }
    for my $c (@c) {
        $c->{a} = JSON::PP::true if $c->{I} eq $active;
        $c->{l} = 0 if $c->{I} eq ($active eq $tree ? $sel : $tree);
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
if ($action eq 'show' && @work > 1) {
    # Сохраняем исходный layout только один раз, не при каждом переключении.
    option('@sidebar-view-layout', $json->encode($same ? $original : normal_layout())) if !$shown || !$same;
    layout(view_layout($pick,$pick));
    option('@sidebar-view-pane',$pick);
} elsif ($action ne 'resize' || !$same || !$left || !exists $index{$shown}) {
    layout($same ? $original : normal_layout());
    if ($shown) {
        option('@sidebar-view-layout',undef);
        option('@sidebar-view-pane',undef);
    }
} else {
    exit 0 if $zoom || $modal || $w < 3;
    my $wanted = view_layout($shown, $focus eq $tree ? $tree : $shown);
    # Смена фокуса меняет историю l/a, но не геометрию. Обработчик события
    # window-layout-changed не должен порождать сам себя.
    for my $l ($wanted,$current) { delete @{$_}{qw(a l)} for leaves($l->{L}) }
    exit 0 if $json->encode($current) eq $json->encode($wanted);
    layout(view_layout($shown,$focus eq $tree ? $tree : $shown));
}
# Между снимком и командой пользователь мог закрыть, переместить или заменить
# панель. Проверяем *порядок* ID непосредственно в очереди команд сервера.
my $guard = '#{==:'.$identity.','.$signature.'}';
push @cmd, 'display-message -p applied';
open my $out, '-|', @tmux, 'if-shell', '-F', '-t', $win, $guard, join(' ; ', @cmd) or die $!;
my $applied = <$out>;
close $out or exit 1;
# Изменение состава панелей уже поставило новый resize в очередь.
exit 0 if $action eq 'resize' && !defined $applied;
die "sidebar: pane list changed\n" unless defined $applied && $applied eq "applied\n";
PERL
