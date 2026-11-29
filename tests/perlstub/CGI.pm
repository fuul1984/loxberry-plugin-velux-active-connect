package CGI;
use strict; use warnings;
sub new { bless {}, shift }
sub param {
    my ($self,$key)=@_;
    my $query=$ENV{QUERY_STRING} // '';
    for my $piece (split /&/, $query) {
        my ($name,$value)=split /=/, $piece, 2;
        next unless defined($name) && $name eq $key;
        $value //= '';
        $value =~ tr/+/ /;
        $value =~ s/%([0-9A-Fa-f]{2})/chr(hex($1))/eg;
        return $value;
    }
    return undef;
}
1;
