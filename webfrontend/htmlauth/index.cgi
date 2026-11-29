#!/usr/bin/perl
use strict;
use warnings;
use utf8;
use IPC::Open2;
use LoxBerry::System;
use LoxBerry::Web;

binmode STDOUT, ':encoding(UTF-8)';
my $method = uc($ENV{'REQUEST_METHOD'} // 'GET');
my $raw = '';
if ($method eq 'POST') {
    # Never put HomeKit passwords or encrypted recovery blobs in QUERY_STRING
    # or the process environment (visible in /proc on many systems).
    my $length = int($ENV{'CONTENT_LENGTH'} // 0);
    if ($length < 0 || $length > 200000) {
        LoxBerry::Web::lbheader('VELUX Active Connect', '', '');
        print 'Anfrage zu gross oder ungültig.';
        LoxBerry::Web::lbfooter();
        exit 0;
    }
    binmode STDIN;
    while (length($raw) < $length) {
        my $n = read(STDIN, my $part, $length - length($raw));
        last if !defined($n) || $n == 0;
        $raw .= $part;
    }
} else {
    $raw = $ENV{'QUERY_STRING'} // '';
}
local $ENV{'REQUEST_METHOD'} = $method;
local $ENV{'CONTENT_LENGTH'} = length($raw);
local $ENV{'QUERY_STRING'} = ($method eq 'POST' ? '' : $raw);
local $ENV{'LBPCONFIGDIR'} = $lbpconfigdir;
local $ENV{'LBPDATADIR'} = $lbpdatadir;
local $ENV{'LBPLOGDIR'} = $lbplogdir;
local $ENV{'LBPBINDIR'} = $lbpbindir;
local $ENV{'LBPTEMPLATEDIR'} = $lbptemplatedir;

my $body = '';
my $script = "$lbpbindir/webui.py";
my $pid = eval {
    my ($child_out, $child_in);
    my $child_pid = open2($child_out, $child_in, '/usr/bin/python3', $script);
    binmode $child_in;
    print {$child_in} $raw;
    close $child_in;
    binmode $child_out, ':encoding(UTF-8)';
    local $/;
    $body = <$child_out> // '';
    close $child_out;
    waitpid($child_pid, 0);
    1;
};
if (!$pid) {
    $body = '<div class="ui-state-error ui-corner-all">Weboberfläche konnte nicht gestartet werden.</div>';
}
LoxBerry::Web::lbheader('VELUX Active Connect', '', '');
print $body;
LoxBerry::Web::lbfooter();
