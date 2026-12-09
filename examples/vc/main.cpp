namespace other {
extern int value;
}

int main() {
    return other::value == 3 ? 0 : 1;
}
